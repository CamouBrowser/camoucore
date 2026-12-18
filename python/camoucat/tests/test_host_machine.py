"""This machine's class on every Camoucat Pro mint (SPEC-PROFILES § 13.3), read without a browser."""

from types import SimpleNamespace
from unittest import mock

import pytest

from camoucore.camoucat import host_machine, utils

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
    monkeypatch.setattr(host_machine, "gpu_name", lambda: "NVIDIA GeForce RTX 3060")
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
    utils.start_virtual_display("virtual", False, {"hardware": "host"})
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
