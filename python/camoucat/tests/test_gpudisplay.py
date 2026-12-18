"""
Tests for camoucat.gpudisplay (headless='virtual-gpu') that need no GPU and go
through this launcher: the launch's display, environment and
prefs, and the identity's native GPU. The display, and the launch kept or failed on
the GPU proof, are camoucore's (core/tests/test_gpudisplay.py).

The real display is browser/tests/native/test_gpu_display.py.

Mirrors typescript/camoucat/tests/gpudisplay.test.ts.
"""

import asyncio
import sys
import warnings
from unittest import mock

import pytest

from camoucore.camoucat import async_api, gpudisplay, host_rendering, server, sync_api, utils
from camoucore.camoucat.product import PRODUCT
from camoucore.camoucat.gpudisplay import (
    GPU_PREFS,
    GpuDevice,
    GpuDisplay,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="virtual-gpu is Linux-only")

NVIDIA = GpuDevice(
    pci_address='0000:01:00.0',
    render_node='/dev/dri/renderD129',
    card_node='/dev/dri/card1',
    vendor_id='0x10de',
    device_id='0x2c02',
    kernel_driver='nvidia',
    nvidia_node='/dev/nvidia0',
)


class TestLaunch:
    @pytest.fixture
    def started(self, monkeypatch):
        monkeypatch.setattr(utils, 'select_gpu', lambda selector: NVIDIA)
        monkeypatch.setattr(GpuDisplay, 'get', lambda self: ':77')

    def test_points_the_launch_at_the_display_with_the_gpu_prefs(self, started):
        kwargs = {'gpu': '01:00.0', 'firefox_user_prefs': {'gfx.webrender.all': False}}
        display, headless = utils.start_virtual_display('virtual-gpu', False, kwargs)

        assert isinstance(display, GpuDisplay) and display.require_gpu
        assert headless is False
        assert kwargs == {
            'virtual_display': ':77',
            # The caller's prefs win.
            'firefox_user_prefs': {**GPU_PREFS, 'gfx.webrender.all': False},
        }

    def test_require_gpu_false_only_warns(self, started):
        display, _ = utils.start_virtual_display('virtual-gpu', False, {'require_gpu': False})
        assert not display.require_gpu

    @pytest.mark.parametrize('option', ['gpu', 'require_gpu'])
    def test_gpu_options_without_virtual_gpu_are_refused(self, option):
        with pytest.raises(ValueError, match="virtual-gpu"):
            utils.start_virtual_display('virtual', False, {option: '0'})

    def test_the_browser_gets_only_x11_settings_no_gpu_overrides(self, started):
        kwargs = {'gpu': '0'}
        utils.start_virtual_display('virtual-gpu', False, kwargs)
        with mock.patch.object(utils, 'installed_verstr', lambda: '150.0.2'), mock.patch.object(
            utils, 'launch_path', lambda **kw: '/nonexistent/camoucat'
        ):
            env = utils.launch_options(headless=False, i_know_what_im_doing=True, env={}, **kwargs)['env']

        assert env['DISPLAY'] == ':77'
        overrides = [
            key for key in env
            if key.startswith(('MESA_', '__GLX_', 'LIBGL_', 'DRI_PRIME', '__NV_'))
        ]
        assert overrides == []

    def test_the_identity_on_the_gpu_display_is_native(self, started):
        """The browser reports the GPU it draws with on the GPU display: no GPU is
        read or written for an identity on the host's OS."""
        kwargs = {'gpu': '0'}
        utils.start_virtual_display('virtual-gpu', False, kwargs)
        with mock.patch.object(utils, '_host_os_key', lambda: 'lin'), mock.patch.object(
            utils, 'installed_verstr', lambda: '150.0.2'
        ), mock.patch.object(utils, 'launch_path', lambda **kw: '/nonexistent/camoucat'):
            options = utils.launch_options(os='linux', headless=False, i_know_what_im_doing=True, **kwargs)

        prefs = options['firefox_user_prefs']
        assert {k: prefs.get(k) for k in GPU_PREFS} == GPU_PREFS
        assert not host_rendering.has_canvas_placeholder(prefs)
        config = ''.join(v for k, v in sorted(options['env'].items()) if k.startswith('CAMOU_CONFIG_'))
        assert 'webGl:' not in config

    def test_a_failed_launch_tears_the_display_down(self, monkeypatch):
        display = mock.Mock()
        monkeypatch.setattr(sync_api, 'start_virtual_display', lambda headless, debug, kwargs: (display, False))
        monkeypatch.setattr(sync_api, 'launch_options', mock.Mock(side_effect=RuntimeError('boom')))

        with pytest.raises(RuntimeError, match='boom'):
            sync_api.NewBrowser(mock.Mock(), headless='virtual-gpu')
        display.kill.assert_called_once()

    @pytest.mark.parametrize('name', PRODUCT.names)
    def test_native_headless_is_read_under_every_name_a_build_ships(self, tmp_path, name):
        pref = 'defaultPref("layers.gpu-process.allow-headless", true);'
        (tmp_path / f'{name}.cfg').write_text(pref)
        assert utils._draws_headless_on_gpu(tmp_path / f'{name}-bin')

    @pytest.mark.parametrize('native, display, warned', [
        (True, True, True),
        (False, True, False),  # headless=True can still be told from a window there
        (True, False, False),  # a caller's own virtual_display=, or no display
    ])
    @pytest.mark.parametrize('via', ['sync', 'async', 'server'])
    def test_a_virtual_display_is_deprecated_once_headless_is_native(
        self, tmp_path, monkeypatch, via, native, display, warned
    ):
        pref = 'defaultPref("layers.gpu-process.allow-headless", true);'
        (tmp_path / 'camoucat.cfg').write_text(pref if native else '')
        options = {'executable_path': str(tmp_path / 'camoucat-bin')}
        started = mock.Mock() if display else None

        class Reached(Exception):
            pass

        reached = mock.Mock(side_effect=Reached)
        start = lambda *a: (started, False)  # noqa: E731
        with warnings.catch_warnings(record=True) as caught, pytest.raises(Reached):
            warnings.simplefilter('always')
            if via == 'server':
                monkeypatch.setattr(server.SERVER, 'start_virtual_display', start)
                monkeypatch.setattr(server.SERVER, 'launch_options', lambda **kw: options)
                monkeypatch.setattr(server.SERVER, '_serve', reached)
                server.launch_server(headless='virtual')
            else:
                module = {'sync': sync_api, 'async': async_api}[via]
                monkeypatch.setattr(module, 'start_virtual_display', start)
                monkeypatch.setattr(module, 'launch_options', lambda **kw: options)
                monkeypatch.setattr(utils, 'pinned_core_count', reached)
                if via == 'sync':
                    sync_api.NewBrowser(mock.Mock(), headless='virtual')
                else:
                    asyncio.run(async_api.AsyncNewBrowser(mock.Mock(), headless='virtual'))

        found = [w for w in caught if 'headless=True' in str(w.message)]
        assert [w.category for w in found] == ([FutureWarning] if warned else [])


class TestHeadlessGpu:
    """headless=True on Linux with no display draws with a GPU, as a desktop does."""

    @pytest.fixture(autouse=True)
    def linux(self, monkeypatch):
        monkeypatch.setattr(utils, '_host_os_key', lambda: 'lin')

    def test_the_named_card_is_handed_to_the_browser(self, monkeypatch):
        picked = []
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: picked.append(gpu) or '/dev/dri/renderD129')
        kwargs = {'gpu': '01:00.0', 'env': {'HOME': '/home/u'}}
        display, headless = utils.start_virtual_display(True, False, kwargs)

        assert (display, headless, picked) == (None, True, ['01:00.0'])
        assert kwargs == {'env': {'HOME': '/home/u', utils.HEADLESS_RENDER_NODE_ENV: '/dev/dri/renderD129'}}

    def test_software_hands_the_browser_an_empty_name(self, monkeypatch):
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: None)
        kwargs = {'gpu': 'software', 'env': {}}
        utils.start_virtual_display(True, False, kwargs)
        # Empty, not unset: launch_options picks a card for a launch that names none.
        assert kwargs == {'env': {utils.HEADLESS_RENDER_NODE_ENV: ''}}

    def test_a_host_with_no_gpu_is_handed_nothing(self, monkeypatch):
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: None)
        kwargs = {'env': {}}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': {}}

    @pytest.mark.parametrize('display', [{'DISPLAY': ':0'}, {'WAYLAND_DISPLAY': 'wayland-0'}])
    def test_a_headless_launch_with_a_display_uses_its_gl(self, monkeypatch, display):
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: pytest.fail('picked a GPU'))
        kwargs = {'env': dict(display)}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': display}

    def test_other_hosts_are_left_alone(self, monkeypatch):
        monkeypatch.setattr(utils, '_host_os_key', lambda: 'win')
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: pytest.fail('picked a GPU'))
        kwargs = {'env': {}}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': {}}

    def test_require_gpu_is_refused(self):
        with pytest.raises(ValueError, match='require_gpu'):
            utils.start_virtual_display(True, False, {'require_gpu': True, 'env': {}})
