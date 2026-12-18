"""
Camoucat Pro before it opens: every Pro option, a Pro build and the Pro
commands need a Pro key, and without one they stop with the waitlist message,
before anything is downloaded or asked of an API. A launch that asks for
nothing Pro reads no key and calls no one. A Pro identity presents this
machine's OS, or Windows from any machine.
"""

import json
import re

import pytest
from click.testing import CliRunner

from camoucore.camoucat import pro, utils
from camoucore.camoucat import __main__ as cli
from camoucore.camoucat.exceptions import ProNotLaunched
from test_pro import KEY, api, build, launch, pro_build  # noqa: F401 - fixtures

WAITLIST = "We will be launching soon! Please join the waitlist here: camoubrowser.com"

PRO_OPTIONS = {
    "profile": "shop-account-1",
    "warm_plan": "standard",
    "managed": True,
    "farm_gpu": False,
    "pool_profile": "prf_00000000-0000-0000-0000-000000000000",
}


def test_the_waitlist_message_is_the_one_people_are_shown():
    assert pro.WAITLIST == WAITLIST


@pytest.mark.parametrize("option", PRO_OPTIONS)
def test_each_pro_option_without_a_key_names_itself_and_the_waitlist(api, build, monkeypatch, option):  # noqa: F811
    with pytest.raises(ProNotLaunched) as refused:
        launch(build, monkeypatch, **{option: PRO_OPTIONS[option]})
    message = str(refused.value)
    assert message.startswith(f"{option} needs a Camoucat Pro key")
    assert message.endswith(WAITLIST)
    assert "CAMOUCAT_PRO_KEY" in message and "camoucat login" in message
    assert api.requests == []


def test_no_managed_proxy_asks_for_nothing(api, build, monkeypatch):  # noqa: F811
    launch(build, monkeypatch, managed=False)
    assert api.requests == []


def test_a_pro_build_without_a_key_names_the_build_and_the_waitlist(api, pro_build, monkeypatch):  # noqa: F811
    with pytest.raises(ProNotLaunched, match=re.escape(WAITLIST) + "$"):
        launch(pro_build, monkeypatch)
    assert api.requests == []


def test_the_gate_reads_no_key_for_a_launch_that_asks_for_nothing_pro(api, build, monkeypatch):  # noqa: F811
    def refuse(*_):
        raise AssertionError("a plain launch read the stored key")

    monkeypatch.setattr(pro, "_stored_key", refuse)
    monkeypatch.setattr(pro, "_stored_path", refuse)
    launch(build, monkeypatch)
    assert api.requests == []


@pytest.mark.parametrize("source", ["argument", "environment", "stored", "stored under the old name"])
def test_any_key_opens_the_gate(api, pro_build, monkeypatch, tmp_path, source):  # noqa: F811
    kwargs = {}
    if source == "argument":
        kwargs["pro_key"] = KEY
    elif source == "environment":
        monkeypatch.setenv("CAMOUCAT_PRO_KEY", KEY)
    elif source == "stored":
        pro.store_key(KEY)
    else:
        # A sign-in made before the rename, in the camoufox config folder.
        old = tmp_path / "XDG_CONFIG_HOME" / "camoufox" / "pro-credentials.json"
        old.parent.mkdir(parents=True)
        old.write_text(json.dumps({"api_key": KEY}))
        old.chmod(0o600)
    options = launch(pro_build, monkeypatch, farm_gpu=False, **kwargs)
    (mint,) = api.calls("/api/v1/leases")
    assert mint["auth"] == f"Bearer {KEY}"
    assert options["env"][pro.LEASE_FILE_ENV]


def test_the_old_names_key_variable_still_opens_the_gate(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CAMOUFOX_PRO_KEY", KEY)
    launch(pro_build, monkeypatch)
    assert api.calls("/api/v1/leases")[0]["auth"] == f"Bearer {KEY}"


# ── what the launcher calls itself ───────────────────────────────────────────


def test_the_launcher_signs_in_and_mints_as_camoucat(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    launch(pro_build, monkeypatch)
    (mint,) = api.calls("/api/v1/leases")
    assert re.fullmatch(r"camoucat-python/\d\S*", mint["body"]["client"])
    assert re.fullmatch(r"camoucat-python/\d\S*", pro.client_name())
    assert "camoufox" not in pro.client_name()


def test_the_device_flow_starts_as_camoucat(monkeypatch):
    sent = []

    def post(route, payload, **kwargs):
        sent.append((route, payload))
        raise pro.ProError("stop here")

    monkeypatch.setattr(pro, "post", post)
    with pytest.raises(pro.ProError):
        pro.login(echo=lambda *_: None)
    assert sent == [("/api/v1/device/start", {"client": pro.client_name()})]


def test_every_call_sends_camoucat_as_its_user_agent(monkeypatch):
    seen = {}

    class Answer:
        status_code = 200
        headers = {}

        def json(self):
            return {}

    def request(method, url, **kwargs):
        seen.update(kwargs["headers"])
        return Answer()

    monkeypatch.setattr(pro.requests, "request", request)
    pro.call("GET", "/api/v1/gpus", key=KEY, base="https://api.example")
    assert seen["User-Agent"] == pro.client_name()


# ── the identity's OS ────────────────────────────────────────────────────────

ALLOWED = {
    "lin": {"lin", "win"},
    "mac": {"mac", "win"},
    "win": {"win"},
}


@pytest.mark.parametrize("host", ALLOWED)
@pytest.mark.parametrize("identity", ["lin", "mac", "win"])
def test_an_identity_presents_this_machines_os_or_windows(host, identity):
    if identity in ALLOWED[host]:
        pro.check_identity_os(identity, host)
    else:
        with pytest.raises(ValueError, match="except a Windows identity, which any machine may present"):
            pro.check_identity_os(identity, host)


def test_a_mac_draws_its_own_os_or_windows():
    assert pro.identity_oses("mac") == ["macos", "windows"]
    assert pro.identity_oses("win") == ["windows"]


def test_a_cross_os_identity_is_refused_before_any_mint(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(pro, "HOST_OS", "linux")
    with pytest.raises(ValueError, match="A macOS identity cannot be presented from this Linux machine"):
        utils.launch_options(executable_path=pro_build, os="macos", headless=True)
    assert api.requests == []


def test_a_mac_launches_its_own_macos_identity(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(pro, "HOST_OS", "macos")
    launch_macos = dict(os="macos", farm_gpu=False)
    monkeypatch.setattr(utils, "get_env_vars", lambda *a, **k: {})
    monkeypatch.setattr(utils, "resolve_verstr", lambda *a: "156.0.1-beta.32")
    utils.launch_options(executable_path=pro_build, headless=True, i_know_what_im_doing=True, **launch_macos)
    (mint,) = api.calls("/api/v1/leases")
    assert mint["body"]["os"] == "macos" and mint["body"]["gpu"] is False


def test_an_unnamed_os_is_drawn_from_the_ones_this_machine_may_present(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(pro, "HOST_OS", "linux")
    monkeypatch.setattr(utils, "get_env_vars", lambda *a, **k: {})
    monkeypatch.setattr(utils, "resolve_verstr", lambda *a: "156.0.1-beta.32")
    for _ in range(6):
        utils.launch_options(executable_path=pro_build, headless=True, farm_gpu=False, i_know_what_im_doing=True)
    assert {call["body"]["os"] for call in api.calls("/api/v1/leases")} <= {"linux", "windows"}


# ── rendering on this machine ────────────────────────────────────────────────


def test_farm_gpu_false_renders_here_and_tells_the_build(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    options = launch(pro_build, monkeypatch, farm_gpu=False)
    assert options["firefox_user_prefs"][pro.RENDER_LOCAL_PREF] is True
    assert pro.RENDER_LOCAL_PREF == "camoufox.pro.render_local"
    assert api.calls("/api/v1/leases")[0]["body"]["gpu"] is False


def test_the_callers_own_render_local_pref_wins(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    options = launch(pro_build, monkeypatch, farm_gpu=False, firefox_user_prefs={pro.RENDER_LOCAL_PREF: False})
    assert options["firefox_user_prefs"][pro.RENDER_LOCAL_PREF] is False


def test_a_farm_launch_sets_no_render_local_pref(api, pro_build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    options = launch(pro_build, monkeypatch)
    assert pro.RENDER_LOCAL_PREF not in options["firefox_user_prefs"]


# ── the commands ─────────────────────────────────────────────────────────────


@pytest.fixture
def no_pro_build(monkeypatch):
    monkeypatch.setattr(cli, "_active_pro_build", lambda: None)


def test_login_without_a_key_or_a_pro_api_is_the_waitlist(api, no_pro_build, monkeypatch):  # noqa: F811
    monkeypatch.delenv(pro.API_ENV)
    result = CliRunner().invoke(cli.cli, ["login"])
    assert result.exit_code == 1
    assert "Camoucat Pro sign-in is not open yet." in result.output
    assert WAITLIST in " ".join(result.output.split())
    assert api.requests == []


def test_login_against_a_pro_api_starts_the_device_flow(api, no_pro_build, monkeypatch):  # noqa: F811
    started = []
    monkeypatch.setattr(pro, "login", lambda **kwargs: started.append(kwargs) or (_ for _ in ()).throw(
        pro.ProError("stopped")))
    result = CliRunner().invoke(cli.cli, ["login"])
    assert started and result.exit_code == 1 and "stopped" in result.output


def test_fetch_pro_without_a_key_is_the_waitlist_and_asks_nothing(api, no_pro_build):  # noqa: F811
    result = CliRunner().invoke(cli.cli, ["fetch", "pro"])
    assert result.exit_code == 1
    assert "`camoucat fetch pro` needs a Camoucat Pro key" in " ".join(result.output.split())
    assert WAITLIST in " ".join(result.output.split())
    assert api.requests == []


def test_a_server_refuses_a_profile_it_cannot_serve():
    from camoucore.camoucat.server import launch_server

    with pytest.raises(ValueError, match="does not support 'profile'"):
        launch_server(profile="shop-account-1")
