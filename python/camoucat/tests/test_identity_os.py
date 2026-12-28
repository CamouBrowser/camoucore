"""Which OS a launch and its contexts claim: this machine's on a standard build, whichever option asks for
another, unless the caller accepts the leaks. Pro renders Windows on Linux, so it also draws that."""

import warnings
from unittest import mock

import pytest

from camoucore.camoucat import pro, sync_api, utils
from camoucore.camoucat._warnings import LeakWarning
from camoucore.camoucat.exceptions import UnsupportedOSSpoof
from camoucore.camoucat.fingerprints import generate_fingerprint, get_random_preset
from test_host_rendering import launch as launched, on_host

HOSTS = {"lin": "linux", "win": "windows", "mac": "macos"}
WINDOWS_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0"


def claimed(host="lin", **kwargs):
    with on_host(host):
        options, _ = launched(**{"i_know_what_im_doing": None, **kwargs})
        return utils.launch_os(options)


@pytest.mark.parametrize("host", HOSTS)
def test_a_plain_launch_claims_this_machines_os_without_a_word(host):
    with warnings.catch_warnings():
        warnings.simplefilter("error", LeakWarning)
        assert {claimed(host) for _ in range(5)} == {HOSTS[host]}


def test_accepting_leaks_does_not_change_the_default():
    assert {claimed(i_know_what_im_doing=True) for _ in range(5)} == {"linux"}


@pytest.mark.parametrize("kwargs", [
    lambda: {"os": "windows"},
    lambda: {"os": ["windows", "macos"]},
    lambda: {"config": {"navigator.userAgent": WINDOWS_UA}},
    lambda: {"fingerprint": generate_fingerprint(os="windows")},
    lambda: {"fingerprint_preset": get_random_preset(os="windows", ff_version="150")},
], ids=["os", "list", "user agent", "fingerprint", "preset"])
def test_another_os_is_refused_however_it_is_asked_for_and_launches_when_accepted(kwargs):
    kwargs = kwargs()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(UnsupportedOSSpoof, match="i_know_what_im_doing=True"):
            claimed(**kwargs)
        assert claimed(i_know_what_im_doing=True, **kwargs) in ("windows", "macos")


def test_a_cpu_no_machine_of_this_os_has_is_another_os():
    arm = {"cpu": {"arch": "arm", "manufacturer": "apple"}}
    with pytest.raises(UnsupportedOSSpoof):
        claimed("win", **arm)
    assert claimed("mac", **arm) == "macos"
    assert claimed("win", i_know_what_im_doing=True, **arm) in ("macos", "linux")


def test_a_list_with_this_machines_os_uses_it():
    with pytest.warns(LeakWarning, match="this launch uses Linux"):
        assert claimed(os=["windows", "macos", "linux"]) == "linux"


def test_a_random_preset_is_one_of_this_machines_os():
    assert {claimed(fingerprint_preset=True) for _ in range(5)} == {"linux"}


def test_a_gpu_without_an_os_still_asks_for_one():
    with pytest.raises(ValueError, match="OS must be set"):
        claimed(webgl_config=("AMD", "Radeon HD 3200 Graphics, or similar"))


def test_passthrough_is_not_asked():
    with on_host():
        utils.launch_options(passthrough=True, headless=True)


def browser(launch_os="linux", host="lin", any_os=False, host_identity=None):
    fake = mock.MagicMock()
    fake.version = "150.0.2"
    env = {pro.LEASE_FILE_ENV: "/lease"} if any_os else {}
    with mock.patch.object(utils, "launch_os", lambda options: launch_os):
        utils.mark_launch_os(fake, {"env": env})
    fake._camoucat_host_identity = host_identity
    return fake


def platform(fake, **kwargs):
    with mock.patch.object(utils, "_host_os_key", lambda: "lin"):
        sync_api.NewContext(fake, **kwargs)
    return fake.new_context.return_value.add_init_script.call_args.args[0]


@pytest.mark.parametrize("launch_os, says", [("linux", "Linux"), ("windows", "Win32"), ("macos", "MacIntel")])
def test_a_context_claims_the_os_the_browser_launched_as(launch_os, says):
    for _ in range(4):
        assert f'setNavigatorPlatform("{says}' in platform(browser(launch_os))


@pytest.mark.parametrize("host_identity", ["lin", None], ids=["native", "canvas noise"])
def test_a_context_on_another_os_is_refused_as_a_launch_is(host_identity):
    with pytest.raises(UnsupportedOSSpoof, match="Camoucat Pro"):
        platform(browser(host_identity=host_identity), os="windows")
    linux_preset = {"navigator": {"platform": "Linux x86_64"}}
    with pytest.raises(UnsupportedOSSpoof):
        platform(browser(host_identity=host_identity), os="windows", preset=linux_preset)
    with pytest.raises(UnsupportedOSSpoof):
        platform(browser(host_identity=host_identity), preset={"navigator": {"platform": "Win32"}})


def test_a_context_on_another_os_is_drawn_when_accepted_or_on_pro():
    assert "Win32" in platform(browser(), os="windows", i_know_what_im_doing=True)
    assert "Win32" in platform(browser(any_os=True), os="windows")


def test_a_browser_launched_some_other_way_has_this_machines_contexts():
    fake = mock.MagicMock()
    fake.version = "150.0.2"
    assert 'setNavigatorPlatform("Linux' in platform(fake)
