"""
Camoucat Pro before it opens: every Pro option, a Pro build and the Pro
commands need a Pro key, and without one they stop with the waitlist message,
before anything is downloaded or asked of an API. A launch that asks for
nothing Pro reads no key and calls no one, and farm_gpu=False (this
machine's own GPU) asks for nothing Pro. Pro supports an identity of this
machine's OS, or Windows from Linux or Windows; any other launches all the same,
with a warning, rendered here as a standard build renders it.
"""

import json
import re

import pytest
from click.testing import CliRunner

from camoucore.camoucat import pro, utils
from camoucore.camoucat import __main__ as cli
from camoucore.camoucat._warnings import LeakWarning
from camoucore.camoucat.exceptions import ProNotLaunched
from test_pro import KEY, api, build, launch, pro_build  # noqa: F401 - fixtures

WAITLIST = "We will be launching soon! Please join the waitlist here: camoubrowser.com"

POOL_PROFILE = "prf_00000000-0000-0000-0000-000000000000"

PRO_OPTIONS = {
    "profile": "shop-account-1",
    "warm_plan": "standard",
    "managed": True,
    "farm_gpu": True,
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
    launch(build, monkeypatch, managed=False, i_know_what_im_doing=True)
    assert api.requests == []


def test_rendering_on_this_machines_gpu_needs_no_key(api, build, monkeypatch):  # noqa: F811
    for holder in (pro, pro.PRO):
        monkeypatch.setattr(holder, "resolve_key", lambda *_: pytest.fail("farm_gpu=False read a key"))
    options = launch(build, monkeypatch, farm_gpu=False, i_know_what_im_doing=True)
    assert pro.RENDER_LOCAL_PREF not in options["firefox_user_prefs"]
    assert api.requests == []


def test_a_pro_build_without_a_key_names_the_build_and_the_waitlist(api, pro_build, monkeypatch):  # noqa: F811
    with pytest.raises(ProNotLaunched, match=re.escape(WAITLIST) + "$"):
        launch(pro_build, monkeypatch)
    assert api.requests == []


def test_the_gate_reads_no_key_for_a_launch_that_asks_for_nothing_pro(api, build, monkeypatch):  # noqa: F811
    def refuse(*_):
        raise AssertionError("a plain launch read the stored key")

    monkeypatch.setattr(pro.PRO, "stored_key", refuse)
    monkeypatch.setattr(pro.PRO, "stored_path", refuse)
    launch(build, monkeypatch, i_know_what_im_doing=True)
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

    monkeypatch.setattr(pro.core.requests, "request", request)
    pro.call("GET", "/api/v1/gpus", key=KEY, base="https://api.example")
    assert seen["User-Agent"] == pro.client_name()


# ── the identity's OS ────────────────────────────────────────────────────────

SUPPORTED = {
    "lin": {"lin", "win"},
    "mac": {"mac"},
    "win": {"win"},
}


def keyed_launch(pro_build, monkeypatch, host, **kwargs):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(pro, "HOST_OS", host)
    monkeypatch.setattr(utils, "get_env_vars", lambda *a, **k: {})
    monkeypatch.setattr(utils, "resolve_verstr", lambda *a: "156.0.1-beta.32")
    return utils.launch_options(executable_path=pro_build, headless=True, **kwargs)


@pytest.mark.parametrize("host", SUPPORTED)
@pytest.mark.parametrize("identity", ["lin", "mac", "win"])
def test_pro_supports_this_machines_os_or_windows_and_warns_for_any_other(host, identity, recwarn):
    supported = identity in SUPPORTED[host]
    assert pro.identity_supported(identity, host) is supported
    assert pro.warn_identity_os(identity, host) is supported
    leaks = [w for w in recwarn if issubclass(w.category, LeakWarning)]
    if supported:
        assert leaks == []
    else:
        (leak,) = leaks
        assert "Camoucat Pro does not support" in str(leak.message)
        assert "no render farm" in str(leak.message)


def test_a_machine_draws_from_the_oses_pro_supports_there():
    assert pro.identity_oses("lin") == ["linux", "windows"]
    assert pro.identity_oses("mac") == ["macos"]
    assert pro.identity_oses("win") == ["windows"]


@pytest.mark.parametrize(
    "host, identity", [("linux", "macos"), ("macos", "linux"), ("macos", "windows"), ("windows", "macos")]
)
def test_a_cross_os_identity_launches_with_a_warning_rendered_here(api, pro_build, monkeypatch, host, identity):  # noqa: F811
    with pytest.warns(LeakWarning, match="Camoucat Pro does not support"):
        options = keyed_launch(pro_build, monkeypatch, host, os=identity)
    (mint,) = api.calls("/api/v1/leases")
    assert mint["body"]["os"] == identity
    # No farm: drawn here, as a standard build draws it, with a standard build's canvas noise.
    assert mint["body"]["gpu"] is False
    assert options["firefox_user_prefs"][pro.RENDER_LOCAL_PREF] is True
    assert pro.RENDER_FILE_ENV not in options["env"]


def test_a_cross_os_warning_is_silenced_like_any_leak_warning(api, pro_build, monkeypatch, recwarn):  # noqa: F811
    keyed_launch(pro_build, monkeypatch, "linux", os="macos", i_know_what_im_doing=True)
    assert not [w for w in recwarn if "Camoucat Pro does not support" in str(w.message)]


def test_a_windows_identity_from_linux_is_supported_and_silent(api, pro_build, monkeypatch, recwarn):  # noqa: F811
    keyed_launch(pro_build, monkeypatch, "linux", os="windows", farm_gpu=False, i_know_what_im_doing=True)
    assert not [w for w in recwarn if "Camoucat Pro does not support" in str(w.message)]


def test_a_mac_launches_its_own_macos_identity(api, pro_build, monkeypatch, recwarn):  # noqa: F811
    keyed_launch(pro_build, monkeypatch, "macos", os="macos", farm_gpu=False, i_know_what_im_doing=True)
    (mint,) = api.calls("/api/v1/leases")
    assert mint["body"]["os"] == "macos" and mint["body"]["gpu"] is False
    assert not [w for w in recwarn if "Camoucat Pro does not support" in str(w.message)]


def test_an_unnamed_os_is_drawn_from_the_ones_pro_supports_here(api, pro_build, monkeypatch):  # noqa: F811
    for _ in range(6):
        keyed_launch(pro_build, monkeypatch, "linux", farm_gpu=False, i_know_what_im_doing=True)
    assert {call["body"]["os"] for call in api.calls("/api/v1/leases")} <= {"linux", "windows"}


# ── where a Pro launch renders ───────────────────────────────────────────────

# farm_gpu left out: the farm only for a Windows identity launched from Linux.
DEFAULT_RENDERING = [
    ("linux", "windows", "farm"),
    ("linux", "linux", "here"),
    ("windows", "windows", "here"),
    ("macos", "macos", "here"),
]


@pytest.mark.parametrize("host, identity, where", DEFAULT_RENDERING)
def test_an_unset_farm_gpu_uses_the_farm_only_for_windows_from_linux(
    api, pro_build, monkeypatch, host, identity, where  # noqa: F811
):
    options = keyed_launch(pro_build, monkeypatch, host, os=identity, i_know_what_im_doing=True)
    (mint,) = api.calls("/api/v1/leases")
    if where == "farm":
        assert "gpu" not in mint["body"]
        assert pro.RENDER_LOCAL_PREF not in options["firefox_user_prefs"]
    else:
        assert mint["body"]["gpu"] is False
        assert options["firefox_user_prefs"][pro.RENDER_LOCAL_PREF] is True


@pytest.mark.parametrize("host", ["linux", "windows"])
def test_farm_gpu_true_asks_for_the_farm_off_a_mac(api, pro_build, monkeypatch, host):  # noqa: F811
    options = keyed_launch(pro_build, monkeypatch, host, os="windows", farm_gpu=True, i_know_what_im_doing=True)
    (mint,) = api.calls("/api/v1/leases")
    assert "gpu" not in mint["body"]
    assert pro.RENDER_LOCAL_PREF not in options["firefox_user_prefs"]


@pytest.mark.parametrize("identity", ["macos", "windows"])
def test_farm_gpu_true_on_a_mac_is_refused_before_anything_is_asked(api, pro_build, monkeypatch, identity):  # noqa: F811
    with pytest.raises(ValueError, match="not available from a Mac"):
        keyed_launch(pro_build, monkeypatch, "macos", os=identity, farm_gpu=True)
    assert api.requests == []


def test_farm_gpu_true_needs_a_pro_build(api, build, monkeypatch):  # noqa: F811
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    with pytest.raises(ValueError, match="farm_gpu=True needs a Camoucat Pro build"):
        launch(build, monkeypatch, farm_gpu=True)


# ── passthrough ──────────────────────────────────────────────────────────────


def test_passthrough_works_on_a_pro_build_with_a_lease_for_this_machine(api, pro_build, monkeypatch):  # noqa: F811
    options = keyed_launch(pro_build, monkeypatch, "linux", passthrough=True, i_know_what_im_doing=True)
    (mint,) = api.calls("/api/v1/leases")
    assert mint["body"]["os"] == "linux" and mint["body"]["gpu"] is False
    assert options["env"][pro.LEASE_FILE_ENV]
    assert options["firefox_user_prefs"][pro.RENDER_LOCAL_PREF] is True


def test_passthrough_and_a_profile_are_two_identities(api, pro_build, monkeypatch):  # noqa: F811
    with pytest.raises(ValueError, match="passthrough=True presents this machine"):
        keyed_launch(pro_build, monkeypatch, "linux", passthrough=True, pool_profile=POOL_PROFILE)
    assert api.calls("/api/v1/leases") == []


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
    monkeypatch.setattr(pro, "HOST_OS", "linux")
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
