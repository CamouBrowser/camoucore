"""This machine's class on every Camoucat Pro mint (SPEC-PROFILES § 13.3), read without a browser."""

from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from camoucore.camoucat import host_machine, utils
from camoucore.camoucat.gpudisplay import GpuDevice, GpuDisplay

from test_pro import KEY, launch, pro  # noqa: F401  (the fake API and its fixtures)
from test_pro import api, build, pro_build  # noqa: F401

FIELDS = {"os", "arch", "gpu", "cores", "memory_gb", "screen"}

# system_profiler SPDisplaysDataType -json on an Apple silicon Mac with a Retina panel and a 1080p monitor.
MAC_DISPLAYS = [
    {
        "_name": "Apple M4 Max",
        "sppci_model": "Apple M4 Max",
        "spdisplays_ndrvs": [
            {"_name": "DELL U2424HE", "_spdisplays_pixels": "1920 x 1080",
             "_spdisplays_resolution": "1920 x 1080 @ 120.00Hz"},
            {"_name": "Color LCD", "_spdisplays_pixels": "3456 x 2234",
             "_spdisplays_resolution": "1728 x 1117 @ 120.00Hz", "spdisplays_main": "spdisplays_yes"},
        ],
    }
]  # fmt: skip


@pytest.fixture
def known(monkeypatch):
    monkeypatch.setattr(host_machine, "gpu_name", lambda address=None: "NVIDIA GeForce RTX 3060")
    monkeypatch.setattr(host_machine, "memory_gb", lambda: 64)
    monkeypatch.setattr(host_machine.os, "cpu_count", lambda: 16)


def test_the_class_is_the_six_fields_and_no_key(known):
    machine = host_machine.machine_class([1920, 1080, 1.0])
    assert set(machine) == FIELDS
    assert machine["gpu"] == "NVIDIA GeForce RTX 3060" and machine["cores"] == 16 and machine["memory_gb"] == 64
    assert machine["os"] in ("linux", "macos", "windows") and machine["arch"] in ("x86_64", "arm64")


def test_a_whole_scale_is_an_integer_and_a_fraction_stays(known):
    assert host_machine.machine_class([1728, 1117, 2.0])["screen"] == [1728, 1117, 2]
    assert isinstance(host_machine.machine_class([1728, 1117, 2.0])["screen"][2], int)
    assert host_machine.machine_class([1280, 720, 1.5])["screen"] == [1280, 720, 1.5]


@pytest.mark.parametrize("screen", [[0, 1080, 1], [1920, 1080, 0], [1920, 1080, 9]])
def test_no_class_for_a_screen_out_of_range(known, screen):
    assert host_machine.machine_class(screen) is None


@pytest.mark.parametrize("machine, arch", [("aarch64", "arm64"), ("arm64", "arm64"), ("AMD64", "x86_64"),
                                           ("x86_64", "x86_64")])  # fmt: skip
def test_arch_is_named_as_the_server_keys_it(monkeypatch, machine, arch):
    monkeypatch.setattr(host_machine.platform, "machine", lambda: machine)
    assert host_machine.arch() == arch


def test_the_mac_gpu_and_main_display_come_from_system_profiler():
    assert host_machine._mac_gpu(MAC_DISPLAYS) == "Apple M4 Max"
    assert host_machine.mac_main_display(MAC_DISPLAYS) == [1728, 1117, 2]


def test_linux_names_the_boot_gpu_from_pci_ids(tmp_path, monkeypatch):
    for address, vendor, device, boot in (("0000:01:00.0", "0x10de", "0x2c02", "0"),
                                          ("0000:70:00.0", "0x1002", "0x13c0", "1")):  # fmt: skip
        directory = tmp_path / address
        directory.mkdir()
        for name, value in (("class", "0x030000"), ("vendor", vendor), ("device", device), ("boot_vga", boot)):
            (directory / name).write_text(value + "\n")
    ids = tmp_path / "pci.ids"
    ids.write_text("# comment\n1002  Advanced Micro Devices, Inc. [AMD/ATI]\n\t13c0  Granite Ridge [Radeon Graphics]\n"
                   "\t\t1043 13c0  a subsystem\n10de  NVIDIA Corporation\n\t2c02  GB203 [GeForce RTX 5080]\n")  # fmt: skip
    monkeypatch.setattr(host_machine, "PCI_IDS", (str(ids),))
    assert host_machine._linux_gpu(tmp_path) == "Granite Ridge [Radeon Graphics]"
    (tmp_path / "0000:70:00.0" / "boot_vga").write_text("0\n")
    monkeypatch.setattr(host_machine, "_nvidia_name", lambda address: None)
    assert host_machine._linux_gpu(tmp_path) == "GB203 [GeForce RTX 5080]"


def test_an_nvidia_card_is_named_as_nvidia_smi_names_it(monkeypatch):
    monkeypatch.setattr(
        host_machine, "_run", lambda command: "00000000:01:00.0, NVIDIA GeForce RTX 5080\n00000000:02:00.0, Other\n"
    )
    assert host_machine._nvidia_name("0000:01:00.0") == "NVIDIA GeForce RTX 5080"


def test_the_presented_screen_is_the_virtual_display_s_then_headless_then_the_monitor(monkeypatch):
    monkeypatch.setitem(utils._DISPLAY_SIZES, ":77", (1920, 1080))
    assert utils.presented_screen(False, ":77", {}) == [1920, 1080, 1]
    assert utils.presented_screen(True, None, {}) == [1366, 768, 1]
    assert utils.presented_screen(True, None, {"MOZ_HEADLESS_WIDTH": "1600", "MOZ_HEADLESS_HEIGHT": "900"}) == [
        1600, 900, 1
    ]  # fmt: skip
    monkeypatch.setattr(host_machine, "primary_display", lambda: [2560, 1440, 1.25])
    assert utils.presented_screen(False, None, {}) == [2560, 1440, 1.25]


def test_a_host_profile_s_virtual_display_is_a_common_screen(monkeypatch):
    monkeypatch.delenv("CAMOUCAT_VIRTUAL_DISPLAY_SIZE", raising=False)
    started = []
    display = SimpleNamespace(get=lambda: ":91", size=(1920, 1080))
    monkeypatch.setattr(utils, "VirtualDisplay", lambda product, debug, screen: started.append(screen) or display)
    utils.start_virtual_display("virtual", False, {"profile": "studio-01", "hardware": "host"})
    assert started == [utils.PASSTHROUGH_SCREEN]
    assert utils._DISPLAY_SIZES[":91"] == (1920, 1080)


def test_every_mint_carries_this_machine(api, pro_build, monkeypatch, known):
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    launch(pro_build, monkeypatch, i_know_what_im_doing=True)
    machine = api.calls("/api/v1/leases")[-1]["body"]["host"]["capability"]["host"]["machine"]
    assert set(machine) == FIELDS and "key" not in machine
    # headless=True: Firefox's headless screen is what the browser presents.
    assert machine["screen"] == [1366, 768, 1]


def test_a_mint_without_a_class_sends_none(api, pro_build, monkeypatch):
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(host_machine, "gpu_name", mock.Mock(side_effect=OSError("no sysfs")))
    launch(pro_build, monkeypatch, i_know_what_im_doing=True)
    assert "machine" not in api.calls("/api/v1/leases")[-1]["body"]["host"]["capability"]["host"]


# ── the card the launch draws on ─────────────────────────────────────────────

BOOT, RTX_5060, RTX_5090 = "0000:00:02.0", "0000:01:00.0", "0000:41:00.0"
SMI = "00000000:01:00.0, NVIDIA GeForce RTX 5060\n00000000:41:00.0, NVIDIA GeForce RTX 5090\n"


def card(address, node, vendor="0x10de", boot=False):
    return GpuDevice(
        pci_address=address, render_node=f"/dev/dri/{node}", card_node=None, vendor_id=vendor, device_id="0x2d05",
        kernel_driver="nvidia" if vendor == "0x10de" else "i915", boot_vga=boot,
    )  # fmt: skip


@pytest.fixture
def cards(tmp_path, monkeypatch):
    """A Linux machine that booted on its Intel GPU and has an RTX 5060 and an RTX 5090."""
    gpus = [card(BOOT, "renderD128", "0x8086", True), card(RTX_5060, "renderD129"), card(RTX_5090, "renderD130")]
    root = tmp_path / "pci"
    for gpu in gpus:
        (root / gpu.pci_address).mkdir(parents=True)
        for name, value in (("class", "0x030000"), ("vendor", gpu.vendor_id), ("device", gpu.device_id),
                            ("boot_vga", str(int(gpu.boot_vga)))):  # fmt: skip
            (root / gpu.pci_address / name).write_text(value + "\n")
    ids = tmp_path / "pci.ids"
    ids.write_text("8086  Intel Corporation\n\t2d05  Boot Graphics\n")
    monkeypatch.setattr(host_machine, "HOST_OS", "linux")
    monkeypatch.setattr(host_machine, "PCI_IDS", (str(ids),))
    monkeypatch.setattr(host_machine, "PCI_DEVICES", root, raising=False)
    monkeypatch.setattr(host_machine, "_run", lambda command: SMI)
    monkeypatch.setattr(utils, "_host_os_key", lambda: "lin")
    monkeypatch.setattr(utils, "enumerate_gpus", lambda: gpus, raising=False)
    monkeypatch.setattr(utils, "select_gpu", lambda selector: next(g for g in gpus if selector in g.pci_address))
    monkeypatch.setattr(
        utils, "headless_render_node",
        lambda selector: None if selector == "software"
        else next(g.render_node for g in gpus if (selector or BOOT) in g.pci_address),
    )  # fmt: skip
    monkeypatch.setattr(GpuDisplay, "get", lambda self: ":77")
    monkeypatch.setattr(utils.VirtualDisplay, "get", lambda self: ":77")
    host_machine.gpu_name.cache_clear()
    yield gpus
    host_machine.gpu_name.cache_clear()
    utils._DISPLAY_SIZES.pop(":77", None)


NATIVE_HEADLESS = 'defaultPref("layers.gpu-process.allow-headless", true);\n'


def minted_gpu(api, pro_build, monkeypatch, headless, draws_headless=True, **kwargs):
    """The GPU the mint of a launch with these options names; `draws_headless`: the build draws headless on a GPU."""
    (Path(pro_build).parent / "camoucat.cfg").write_text(NATIVE_HEADLESS if draws_headless else "// older build\n")
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(utils, "get_env_vars", lambda *a, **k: {})
    monkeypatch.setattr(utils, "resolve_verstr", lambda *a: "156.0.1-beta.32")
    kwargs = {"env": {}, **kwargs}
    _, headless = utils.start_virtual_display(headless, False, kwargs)
    utils.launch_options(
        executable_path=pro_build, os="linux", headless=headless, i_know_what_im_doing=True, farm_gpu=False, **kwargs
    )
    return api.calls("/api/v1/leases")[-1]["body"]["host"]["capability"]["host"]["machine"]["gpu"]


@pytest.mark.parametrize("headless", [True, "virtual-gpu"])
@pytest.mark.parametrize("address, name", [(RTX_5060, "NVIDIA GeForce RTX 5060"), (RTX_5090, "NVIDIA GeForce RTX 5090")])
def test_the_class_names_the_card_the_launch_draws_on(api, pro_build, monkeypatch, cards, headless, address, name):
    assert minted_gpu(api, pro_build, monkeypatch, headless, gpu=address) == name


def test_a_launch_that_picks_no_card_is_named_after_the_boot_one(api, pro_build, monkeypatch, cards):
    assert minted_gpu(api, pro_build, monkeypatch, True) == "Boot Graphics"
    # A display's GL draws here, whatever card an earlier launch picked.
    assert minted_gpu(api, pro_build, monkeypatch, True, env={"DISPLAY": ":0"}) == "Boot Graphics"


def test_a_display_number_reused_by_xvfb_names_no_earlier_card(api, pro_build, monkeypatch, cards):
    assert minted_gpu(api, pro_build, monkeypatch, "virtual-gpu", gpu=RTX_5090) == "NVIDIA GeForce RTX 5090"
    assert minted_gpu(api, pro_build, monkeypatch, "virtual") == "software"


# ── a launch that draws in software ──────────────────────────────────────────


@pytest.mark.parametrize("headless, options", [
    ("virtual", {}),
    (True, {"gpu": "software"}),
    # A build from before headless drew on a GPU ignores the card it is handed.
    (True, {"draws_headless": False}),
    (True, {"draws_headless": False, "gpu": RTX_5090}),
])  # fmt: skip
def test_the_class_says_software_when_no_gpu_draws(api, pro_build, monkeypatch, cards, headless, options):
    assert minted_gpu(api, pro_build, monkeypatch, headless, **options) == "software"


def test_the_class_says_software_for_a_build_without_a_cfg(tmp_path, monkeypatch, cards):
    env = {utils.HEADLESS_RENDER_NODE_ENV: "/dev/dri/renderD129"}
    assert utils.rendering_gpu(True, None, env, str(tmp_path / "camoucat-bin")) == "software"


def test_a_display_less_headless_launch_with_no_gpu_is_software(api, pro_build, monkeypatch, cards):
    monkeypatch.setattr(utils, "headless_render_node", lambda selector: None)
    assert minted_gpu(api, pro_build, monkeypatch, True) == "software"


def test_a_machine_with_no_gpu_is_software(tmp_path, monkeypatch, cards):
    monkeypatch.setattr(host_machine, "PCI_DEVICES", tmp_path / "none")
    host_machine.gpu_name.cache_clear()
    assert host_machine.machine_class([1920, 1080, 1])["gpu"] == "software"


def test_a_display_the_launcher_did_not_start_keeps_the_primary_card(api, pro_build, monkeypatch, cards):
    """What a caller's own X display draws with is not known here."""
    assert minted_gpu(api, pro_build, monkeypatch, False, virtual_display=":55") == "Boot Graphics"
    assert minted_gpu(api, pro_build, monkeypatch, False, env={"DISPLAY": ":0"}) == "Boot Graphics"


@pytest.mark.parametrize("host", ["mac", "win"])
@pytest.mark.parametrize("draws_headless", [True, False])
def test_headless_on_macos_and_windows_names_the_card(api, pro_build, monkeypatch, cards, host, draws_headless):
    monkeypatch.setattr(utils, "_host_os_key", lambda: host)
    assert minted_gpu(api, pro_build, monkeypatch, True, draws_headless=draws_headless) == "Boot Graphics"


def test_gpu_software_survives_to_the_browser(pro_build, monkeypatch, cards, api):
    """launch_options picked the boot card again for a launch that had asked for software."""
    monkeypatch.setenv(pro.KEY_ENV, KEY)
    monkeypatch.setattr(utils, "get_env_vars", lambda *a, **k: {})
    monkeypatch.setattr(utils, "resolve_verstr", lambda *a: "156.0.1-beta.32")
    kwargs = {"gpu": "software", "env": {}}
    utils.start_virtual_display(True, False, kwargs)
    options = utils.launch_options(
        executable_path=pro_build, os="linux", headless=True, i_know_what_im_doing=True, farm_gpu=False, **kwargs
    )
    # The browser reads an empty name as none.
    assert not options["env"].get(utils.HEADLESS_RENDER_NODE_ENV)


def test_any_profile_s_virtual_display_is_a_common_screen(monkeypatch):
    """Whether a profile is a host profile is known only from its lease, minted after the display
    starts; a host profile launched without hardware= presented a 1x1 screen."""
    monkeypatch.delenv(utils.PRODUCT.env_var(utils.SCREEN_KEY), raising=False)
    monkeypatch.setattr(utils.VirtualDisplay, "get", lambda self: ":78")
    display, _ = utils.start_virtual_display("virtual", False, {"profile": "studio-01"})
    assert display.size == (1920, 1080)
    assert utils.presented_screen(False, ":78", {}) == [1920, 1080, 1]
    plain, _ = utils.start_virtual_display("virtual", False, {})
    assert plain.size == (1, 1)
