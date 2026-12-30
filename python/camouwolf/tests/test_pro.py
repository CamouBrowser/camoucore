"""A Camouwolf Pro build's launch: its lease, and the GPU it names, are held before the browser exists.

The Pro API is a stand-in for the HTTP call, answering in the server's own
shapes, and the browser one for Playwright: nothing here reaches the network or
starts a process.
"""

import asyncio
import base64
import json
import os
import stat
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from camoucore.camouwolf import async_api, pro, server, sync_api, utils
from camoucore.camouwolf.exceptions import (
    GpuUnavailable,
    LeaseRefused,
    NotSignedIn,
    ProNotAvailable,
    UnsupportedOSSpoof,
)
from camoucore.camouwolf.gpudisplay import GpuDisplay
from camoucore.camouwolf.webgl import chrome_gpus
from camoucore.launcher import pro as core_pro

BUILD_HASH = 'sha256:' + 'ab' * 32
KEY = 'cfp_live_' + 'k' * 43
RENDER_TOKEN = 'a-render-token'
# Two GPUs the farm serves, and one it does not.
NVIDIA = [pair for pair in sorted(chrome_gpus('win')) if 'NVIDIA' in pair[0]]
SERVED, OTHER = NVIDIA[:2], NVIDIA[2]
MAC_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36'


def token_for(lease_id):
    now = int(time.time())
    raw = (
        bytes([1, 0]) + lease_id.bytes + (42).to_bytes(8, 'big') + bytes(16) + bytes.fromhex('ab' * 32)
        + now.to_bytes(8, 'big') + (now + 1800).to_bytes(8, 'big') + bytes([0, 1]) + os.urandom(64)
    )
    return 'cfl1_' + base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


class FakeApi:
    """The Pro API's routes, and in `events` the order of everything a launch did."""

    def __init__(self):
        self.events = []
        self.bodies = {}
        self.served = [renderer for _, renderer in SERVED]
        self.refuse = {}
        self.gpu = lambda persona: {'mode': 'farm', 'renderer': persona[1], 'prefs': {}, 'render': {
            'endpoint': 'wss://render.example', 'token': RENDER_TOKEN, 'expires_at': 4102444800,
        }}
        self.heartbeat_s = 60
        self.changed = threading.Condition()

    def request(self, method, url, *, json=None, headers, **_):  # noqa: A002
        route = '/' + url.split('/', 3)[3].partition('?')[0]
        name = 'heartbeat' if route.endswith('/heartbeat') else 'release' if route.endswith('/release') else route
        assert headers['Authorization'] == f'Bearer {KEY}'
        status, answer = self.refuse.get(name) or (200, self.answer(name, route, json))
        with self.changed:
            self.events.append(f'{method} {name}')
            self.bodies[name] = json
            self.changed.notify_all()
        return SimpleNamespace(status_code=status, headers={}, json=lambda: answer)

    def answer(self, name, route, body):
        now = datetime.now(timezone.utc).isoformat()
        if name == '/api/v1/gpus':
            return {'os': 'windows', 'chrome': '152.0.7977.42', 'renderers': self.served}
        if name == '/api/v1/leases':
            lease_id = uuid.uuid4()
            return {
                'lease_id': f'lse_{lease_id}', 'server_time': now, 'token': token_for(lease_id),
                'limits': {'heartbeat_s': self.heartbeat_s}, 'host': {'fidelity': 'native'},
                'gpu': self.gpu(body['persona']) if body.get('gpu') is not False else None, 'notices': [],
            }
        if name == 'heartbeat':
            lease_id = uuid.UUID(route.split('/')[4].removeprefix('lse_'))
            return {'server_time': now, 'token': token_for(lease_id), 'gpu': None, 'notices': []}
        return {'released': True}

    def wait_for(self, predicate):
        with self.changed:
            assert self.changed.wait_for(predicate, 5), self.events


@pytest.fixture(autouse=True)
def os_policy():
    """The real one, not the suite's: which identity a Pro build takes is tested here."""


@pytest.fixture(autouse=True)
def api(monkeypatch, tmp_path):
    fake = FakeApi()
    for name in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv('CAMOUWOLF_PRO_KEY', KEY)
    for name in ('CAMOUWOLF_PRO_API', core_pro.LEASE_FILE_ENV, pro.RENDER_FILE_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(core_pro.requests, 'request', fake.request)
    monkeypatch.setattr(core_pro, 'MINT_RETRY_S', ())
    monkeypatch.setattr(utils, 'OS_NAME', 'lin')
    # A probe starts a browser on this machine's own card.
    monkeypatch.setattr(utils, 'host_gpu', lambda *_: pytest.fail('the host GPU was probed'))
    draw = utils.generate_fingerprint
    monkeypatch.setattr(utils, 'generate_fingerprint', lambda **k: fake.events.append('draw') or draw(**k))
    yield fake
    pro.PRO.release_all()


@pytest.fixture
def pro_options(options, bundle):
    """launch_options() for a Pro build."""
    (bundle.parent / 'pro-build.json').write_text(
        json.dumps({'build_hash': BUILD_HASH, 'version': '152.0.7977.42-pro.1', 'target': 'linux-x86_64'})
    )
    return lambda **kwargs: options(**{'i_know_what_im_doing': True, **kwargs})


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def claimed(launch):
    config = utils.launch_config(launch)
    return config['webGl:vendor'], config['webGl:renderer']


class Browser:
    def __init__(self):
        self.handlers = {}
        self.contexts = []
        self.identities = []

    def on(self, event, handler):
        self.handlers[event] = handler

    def close(self):
        """A browser that closes says so."""
        self.handlers[next(iter(self.handlers))]()

    def new_browser_cdp_session(self):
        return self

    def new_context(self, **kwargs):
        self.contexts.append(kwargs)
        return SimpleNamespace(close=lambda: None)

    def send(self, method, params=None):
        if method == 'Target.getBrowserContexts':
            return {'browserContextIds': [str(i) for i in range(len(self.contexts))]}
        self.identities.append(json.loads(params['identity']))

    def detach(self):
        pass


class Playwright:
    """Records what is on disk at the moment the browser process would start."""

    def __init__(self, api, error=None):
        self.chromium = self
        self.browser = Browser()
        self.api, self.error = api, error

    def launch(self, **options):
        self.api.events.append('browser')
        self.options = options
        self.files = {
            name: (Path(options['env'][name]).read_text(), mode(Path(options['env'][name])))
            for name in (core_pro.LEASE_FILE_ENV, pro.RENDER_FILE_ENV)
        }
        if self.error:
            raise self.error
        return self.browser

    launch_persistent_context = launch


class AsyncPlaywright(Playwright):
    async def launch(self, **options):
        return super().launch(**options)


def start(playwright, kind='sync', **kwargs):
    if kind == 'async':
        playwright = AsyncPlaywright(playwright.api, playwright.error)
        asyncio.run(async_api.AsyncNewBrowser(playwright, **kwargs))
    else:
        sync_api.NewBrowser(playwright, persistent_context=kind == 'persistent', **kwargs)
    return playwright


@pytest.fixture
def launch(pro_options, bundle):
    """What NewBrowser takes to launch the Pro build."""
    return {
        'executable_path': bundle, 'headless': True, 'exclude_addons': [utils.DefaultAddons.UBO],
        'i_know_what_im_doing': True,
    }


# ── before the browser exists ────────────────────────────────────────────────


@pytest.mark.parametrize('kind', ['sync', 'persistent', 'async'])
def test_the_gpu_and_the_lease_are_settled_before_the_browser_starts(api, launch, kind):
    playwright = start(Playwright(api), kind, **launch)

    assert api.events == ['GET /api/v1/gpus', 'draw', 'POST /api/v1/leases', 'browser']
    mint = api.bodies['/api/v1/leases']
    vendor, renderer = mint['persona']
    assert claimed(playwright.options) == (vendor, renderer) and renderer in api.served
    assert mint['os'] == 'windows' and mint['build_hash'] == BUILD_HASH
    assert mint['client'].startswith('camouwolf-python/')
    assert utils.launch_os(playwright.options) == 'windows'

    lease, lease_mode = playwright.files['CAMOU_LEASE_FILE']
    render, render_mode = playwright.files['CAMOUWOLF_RENDER_FILE']
    assert lease_mode == render_mode == 0o600
    assert json.loads(lease)['os'] == 'windows'
    assert json.loads(render) == api.gpu((vendor, renderer))['render']


def test_no_secret_is_in_the_options_but_the_files(pro_options, capfd):
    options = pro_options(debug=True)
    lease = json.loads(Path(options['env']['CAMOU_LEASE_FILE']).read_text())['token']
    del options['env']['CAMOUWOLF_PRO_KEY']  # the caller's own environment
    printed = capfd.readouterr()
    for secret in (KEY, RENDER_TOKEN, lease):
        assert secret not in json.dumps(options, default=str) + printed.out + printed.err


def test_every_draw_is_of_a_gpu_the_farm_serves(api, pro_options):
    api.served = [SERVED[1][1]]
    assert {claimed(pro_options()) for _ in range(5)} == {SERVED[1]}


def test_your_own_gpu_is_claimed_when_the_farm_serves_it(api, pro_options):
    assert claimed(pro_options(os='windows', webgl_config=SERVED[0])) == SERVED[0]
    assert api.bodies['/api/v1/leases']['persona'] == list(SERVED[0])


def test_pro_rendering_may_be_named(pro_options):
    assert claimed(pro_options(rendering='pro')) in SERVED


def test_a_lease_file_left_in_the_environment_is_not_used(pro_options, monkeypatch):
    for name in ('CAMOU_LEASE_FILE', 'CAMOUWOLF_RENDER_FILE'):
        monkeypatch.setenv(name, '/run/stale.json')
    env = pro_options()['env']
    assert Path(env['CAMOU_LEASE_FILE']).exists() and Path(env['CAMOUWOLF_RENDER_FILE']).exists()


def test_the_proxy_is_the_pages_alone(pro_options):
    proxy = {'server': 'http://my.proxy:8080'}
    assert pro_options(proxy=proxy)['proxy'] == proxy


# ── nothing less will do ─────────────────────────────────────────────────────


@pytest.mark.parametrize('kwargs, error, says', [
    ({'rendering': 'host'}, ValueError, 'render farm'),
    ({'rendering': 'spoofed'}, ValueError, 'render farm'),
    ({'passthrough': True}, ValueError, 'render farm'),
    ({'os': 'linux'}, UnsupportedOSSpoof, 'Windows identity'),
    ({'os': 'macos'}, UnsupportedOSSpoof, 'Windows identity'),
    ({'os': ['windows', 'linux']}, UnsupportedOSSpoof, 'Windows identity'),
    ({'config': {'navigator.userAgent': MAC_UA}}, UnsupportedOSSpoof, 'Windows identity'),
    ({'fingerprint': {'navigator': {'userAgent': MAC_UA}}}, UnsupportedOSSpoof, 'Windows identity'),
], ids=lambda value: str(value)[:40] if isinstance(value, dict) else '')
def test_what_a_pro_build_cannot_draw_is_refused_before_any_request(api, pro_options, kwargs, error, says):
    with pytest.raises(error, match=says):
        pro_options(**kwargs)
    assert api.events == []


def test_another_host_is_refused_before_any_request(api, pro_options, monkeypatch):
    monkeypatch.setattr(utils, 'OS_NAME', 'win')
    with pytest.raises(UnsupportedOSSpoof, match='Linux machine'):
        pro_options()
    assert api.events == []


def test_a_display_on_this_machines_gpu_is_refused_before_any_request(api, pro_options):
    with pytest.raises(ValueError, match="headless='virtual-gpu'"):
        pro_options(headless=False, virtual_display=object.__new__(GpuDisplay))
    assert api.events == []


def test_no_key_is_refused_before_any_request(api, pro_options, monkeypatch):
    monkeypatch.delenv('CAMOUWOLF_PRO_KEY')
    with pytest.raises(NotSignedIn, match=r'^Camouwolf Pro needs a key: set CAMOUWOLF_PRO_KEY\.$'):
        pro_options()
    assert api.events == []


@pytest.mark.parametrize('served', [[], ['ANGLE (NVIDIA, a card nobody recorded, D3D11)']], ids=['none', 'unrecorded'])
def test_no_served_gpu_is_no_launch(api, pro_options, served):
    api.served = served
    with pytest.raises(GpuUnavailable, match='serves no GPU'):
        pro_options()
    assert api.events == ['GET /api/v1/gpus']


@pytest.mark.parametrize('named', [
    {'os': 'windows', 'webgl_config': OTHER},
    {'fingerprint_preset': {
        'navigator': {'userAgent': MAC_UA.replace('Macintosh; Intel Mac OS X 10_15_7', 'Windows NT 10.0; Win64; x64')},
        'webgl': {'unmaskedVendor': OTHER[0], 'unmaskedRenderer': OTHER[1]},
    }},
    {'config': {'webGl:vendor': OTHER[0], 'webGl:renderer': OTHER[1]}},
    {'fingerprint': 'recorded'},
], ids=['webgl_config', 'preset', 'config', 'fingerprint'])
def test_your_own_gpu_the_farm_does_not_serve_is_refused_here(api, pro_options, named):
    if 'fingerprint' in named:
        named = {'fingerprint': utils.draw_fingerprint('windows', None, None, OTHER)}
    with pytest.raises(ValueError) as refused:
        pro_options(**named)
    assert OTHER[1] in str(refused.value) and all(renderer in str(refused.value) for renderer in api.served)
    assert 'POST /api/v1/leases' not in api.events


def test_a_refused_lease_is_no_launch(api, launch):
    api.refuse['/api/v1/leases'] = (503, {'error': 'gpu_unavailable', 'message': 'No GPU is free.'})
    with pytest.raises(GpuUnavailable, match='No GPU is free'):
        start(Playwright(api), **launch)
    assert 'browser' not in api.events


@pytest.mark.parametrize('gpu', [
    lambda persona: None,
    lambda persona: {'mode': 'farm', 'renderer': persona[1], 'render': None},
    lambda persona: {'mode': 'farm', 'renderer': OTHER[1], 'render': {'token': RENDER_TOKEN}},
], ids=['no section', 'no document', 'another GPU'])
def test_a_lease_without_the_gpu_is_given_back(api, launch, tmp_path, gpu):
    api.gpu = gpu
    with pytest.raises(GpuUnavailable, match='lease'):
        start(Playwright(api), **launch)
    assert api.events[-1] == 'POST release'
    assert list((tmp_path / 'XDG_RUNTIME_DIR' / 'camouwolf-pro').iterdir()) == []


def test_a_standard_build_still_says_pro_is_not_out(api, options, monkeypatch):
    with pytest.raises(ProNotAvailable, match='needs Camouwolf Pro.*not out yet'):
        options(rendering='pro')
    # Nor is a standard build downloaded only to say it.
    monkeypatch.setattr(utils, 'launch_path', lambda: pytest.fail('a browser was fetched'))
    monkeypatch.setattr(utils, 'get_active_path', lambda: None)
    with pytest.raises(ProNotAvailable):
        options(rendering='pro', executable_path=None)
    assert api.events == []


# ── while the browser runs, and after ────────────────────────────────────────


@pytest.mark.parametrize('kind', ['sync', 'persistent', 'async'])
def test_the_lease_is_given_back_when_the_browser_closes(api, launch, kind):
    playwright = start(Playwright(api), kind, **launch)
    assert playwright.browser.pro.lease_id.startswith('lse_')
    playwright.browser.handlers['close' if kind == 'persistent' else 'disconnected']()
    api.wait_for(lambda: 'POST release' in api.events)
    assert api.bodies['release'] == {'reason': 'clean_exit'}


@pytest.mark.parametrize('kind', ['sync', 'async'])
def test_the_lease_is_given_back_when_the_launch_fails(api, launch, kind):
    playwright = Playwright(api, error=RuntimeError('no such library'))
    with pytest.raises(RuntimeError, match='no such library'):
        start(playwright, kind, **launch)
    assert api.events[-1] == 'POST release' and not pro.PRO.live


def test_a_lease_the_browser_refuses_is_a_typed_error(api, launch):
    error = RuntimeError('Target closed\ncamoufox-pro: lease refused (render_version)\n')
    with pytest.raises(LeaseRefused, match='refused its Camouwolf Pro lease') as refused:
        start(Playwright(api, error), **launch)
    assert refused.value.reason == 'render_version'
    assert api.events[-1] == 'POST release'


def test_the_lease_is_renewed_and_given_back_at_exit(api, pro_options):
    api.heartbeat_s = 0.05
    options = pro_options()
    files = [Path(options['env'][name]) for name in ('CAMOU_LEASE_FILE', 'CAMOUWOLF_RENDER_FILE')]
    render = files[1].read_text()
    api.wait_for(lambda: api.events.count('POST heartbeat') >= 2)
    assert files[1].read_text() == render and mode(files[0]) == 0o600
    pro.PRO.release_all()
    assert api.bodies['release'] == {'reason': 'driver_shutdown'}
    assert not any(file.exists() for file in files)


def test_a_lease_minted_for_a_running_browser_asks_for_no_gpu(api, pro_options):
    api.heartbeat_s = 0.05
    options = pro_options()
    render = Path(options['env']['CAMOUWOLF_RENDER_FILE']).read_text()
    api.refuse['heartbeat'] = (404, {'error': 'lease_not_found', 'message': 'gone'})
    api.wait_for(lambda: api.events.count('POST /api/v1/leases') >= 2)
    assert api.bodies['/api/v1/leases']['gpu'] is False
    assert Path(options['env']['CAMOUWOLF_RENDER_FILE']).read_text() == render


def test_options_launch_one_browser(api, pro_options):
    options = pro_options()
    sync_api.NewBrowser(Playwright(api), from_options=options)
    with pytest.raises(ValueError, match='already held by another browser'):
        sync_api.NewBrowser(Playwright(api), from_options=options)
    assert 'POST release' not in api.events


def test_a_server_holds_the_lease_while_it_serves(api, launch, monkeypatch):
    served = []

    def serve(config, display):
        served.append(pro.PRO.live[config['env']['CAMOU_LEASE_FILE']].claimed)

    monkeypatch.setattr(server.SERVER, '_serve', serve)
    server.launch_server(**launch)
    assert served == [True] and api.events[-1] == 'POST release'


# ── a context of the browser ─────────────────────────────────────────────────


@pytest.mark.parametrize('canvas_noise', [None, False])
def test_a_context_claims_the_launchs_gpu(api, pro_options, canvas_noise):
    playwright = Playwright(api)
    options = pro_options(canvas_noise=canvas_noise, locale='en-US')
    browser = sync_api.NewBrowser(playwright, from_options=options)
    for _ in range(3):
        sync_api.NewContext(browser, i_know_what_im_doing=True)
    assert {(i['webGl:vendor'], i['webGl:renderer']) for i in browser.identities} == {claimed(options)}
    assert api.events.count('POST /api/v1/leases') == 1


@pytest.mark.parametrize('how', ['webgl_config', 'fingerprint', 'config'])
def test_a_context_on_another_gpu_is_refused(api, pro_options, how):
    options = pro_options(os='windows', webgl_config=SERVED[0], locale='en-US')
    browser = sync_api.NewBrowser(Playwright(api), from_options=options)
    another = {
        'webgl_config': SERVED[1],
        'fingerprint': utils.draw_fingerprint('windows', None, None, SERVED[1]) if how == 'fingerprint' else None,
        'config': {'webGl:renderer': SERVED[1][1]},
    }[how]
    with pytest.raises(ValueError) as refused:
        sync_api.NewContext(browser, i_know_what_im_doing=True, **{how: another})
    assert SERVED[0][1] in str(refused.value)
    assert browser.contexts == []
