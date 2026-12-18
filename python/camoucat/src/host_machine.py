"""
This machine's class, as a Camoucat Pro lease sends it (host.capability.host.machine).

A host profile's hardware half is the machine it runs on, so every lease says
which machine that is: its OS, CPU architecture, primary GPU, logical cores,
memory and the screen the browser presents. All of it is read from the OS
without starting a browser, and the slow reads (the GPU, the memory, macOS's
display list) once per process.
"""

import functools
import json
import logging
import os
import platform
import subprocess  # nosec
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

log = logging.getLogger("camoucat.pro")

HOST_OS = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)

# The machine class's `gpu` when no GPU draws the page.
SOFTWARE = "software"

# Firefox's headless widget reports this screen unless MOZ_HEADLESS_WIDTH/HEIGHT say otherwise.
HEADLESS_SCREEN = (1366, 768)

# Where Linux lists the PCI devices, by address.
PCI_DEVICES = Path("/sys/bus/pci/devices")
# Where lspci reads PCI names from.
PCI_IDS = ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids")
# The display adapters Windows lists that draw nothing of their own.
_WINDOWS_STAND_INS = ("Microsoft Basic Display Adapter", "Microsoft Remote Display Adapter")
_WINDOWS_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_RUN_TIMEOUT_S = 5

Screen = List[Union[int, float]]


def machine_class(screen: Sequence[Union[int, float]], gpu: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    The machine object of a mint: this machine, presenting `screen` ([width,
    height, scale]) and drawing on the GPU at PCI address `gpu`, on none
    (SOFTWARE), or on its primary one when the launch doesn't say.
    """
    try:
        return {
            "os": HOST_OS,
            "arch": arch(),
            "gpu": SOFTWARE if gpu == SOFTWARE else gpu_name(gpu),
            "cores": max(1, min(1024, os.cpu_count() or 1)),
            "memory_gb": memory_gb(),
            "screen": _screen(screen),
        }
    except Exception as error:  # nosec
        # The mint goes ahead without it: a host profile is then machine_unknown.
        log.debug("camoucat-pro: could not read this machine's class: %s", error)
        return None


def arch() -> str:
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64", "x64"):
        return "x86_64"
    return machine[:32] or "unknown"


@functools.lru_cache(maxsize=None)
def memory_gb() -> int:
    """Total RAM in GiB, rounded to the nearest one."""
    return max(1, min(65536, round(_memory_bytes() / 2**30)))


def _memory_bytes() -> int:
    if HOST_OS == "linux":
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
        raise OSError("/proc/meminfo has no MemTotal")
    if HOST_OS == "macos":
        return int(_run(["sysctl", "-n", "hw.memsize"]))
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
        raise OSError("GlobalMemoryStatusEx failed")
    return int(status.ullTotalPhys)


@functools.lru_cache(maxsize=None)
def gpu_name(address: Optional[str] = None) -> str:
    """
    The model name of the GPU at PCI address `address` (Linux, where a launch
    picks its card), or of the primary GPU, as the OS reports it; SOFTWARE on a
    machine where the OS lists none.
    """
    if HOST_OS == "macos":
        name = _mac_gpu(_mac_displays())
    elif HOST_OS == "windows":
        name = _windows_gpu()
    else:
        name = _linux_gpu(PCI_DEVICES, address)
    return (name or "").strip()[:128] or SOFTWARE


# ── macOS ────────────────────────────────────────────────────────────────────


@functools.lru_cache(maxsize=None)
def _mac_displays() -> List[Dict[str, Any]]:
    return json.loads(_run(["system_profiler", "SPDisplaysDataType", "-json"])).get("SPDisplaysDataType") or []


def _mac_gpu(adapters: List[Dict[str, Any]]) -> Optional[str]:
    for adapter in adapters:
        name = adapter.get("sppci_model") or adapter.get("_name")
        if name:
            return str(name)
    return None


def mac_main_display(adapters: List[Dict[str, Any]]) -> Optional[Screen]:
    """The main display in points, and its backing scale, from system_profiler's list."""
    for adapter in adapters:
        for display in adapter.get("spdisplays_ndrvs") or ():
            if display.get("spdisplays_main") != "spdisplays_yes":
                continue
            points = _pair(display.get("_spdisplays_resolution"))
            pixels = _pair(display.get("_spdisplays_pixels")) or points
            if points:
                return [points[0], points[1], round(pixels[0] / points[0], 2) if pixels else 1]
    return None


def _pair(text: Any) -> Optional[Tuple[int, int]]:
    # "1728 x 1117 @ 120.00Hz", "3456 x 2234"
    try:
        width, rest = str(text).split(" x ", 1)
        return int(width), int(rest.split()[0])
    except (ValueError, IndexError):
        return None


# ── Linux ────────────────────────────────────────────────────────────────────


def _linux_gpu(root: Path, address: Optional[str] = None) -> Optional[str]:
    """The GPU at `address`, else the boot GPU (the one the firmware drew with), else the first display controller."""
    devices = sorted(
        (path for path in root.glob("*") if _read(path / "class").startswith("0x03")),
        key=lambda path: (path.name != address, _read(path / "boot_vga") != "1", path.name),
    )
    if not devices:
        return None
    device = devices[0]
    vendor, product = _read(device / "vendor")[2:], _read(device / "device")[2:]
    if vendor == "10de":
        name = _nvidia_name(device.name)
        if name:
            return name
    return pci_name(vendor, product) or f"{vendor}:{product}"


def _nvidia_name(address: str) -> Optional[str]:
    try:
        listing = _run(["nvidia-smi", "--query-gpu=pci.bus_id,name", "--format=csv,noheader"])
    except (OSError, subprocess.SubprocessError):
        return None
    for line in listing.splitlines():
        bus, _, name = line.partition(",")
        # nvidia-smi writes the domain with eight digits: 00000000:01:00.0
        if bus.strip().lower().endswith(address.lower()):
            return name.strip()
    return None


def pci_name(vendor: str, device: str, sources: Optional[Sequence[str]] = None) -> Optional[str]:
    """The device's name in pci.ids, as lspci prints it."""
    for source in PCI_IDS if sources is None else sources:
        try:
            lines = Path(source).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        in_vendor = False
        for line in lines:
            if not line or line.startswith("#"):
                continue
            if not line.startswith("\t"):
                in_vendor = line[:4].lower() == vendor.lower()
            elif in_vendor and not line.startswith("\t\t") and line[1:5].lower() == device.lower():
                return line[5:].strip()
    return None


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


# ── Windows ──────────────────────────────────────────────────────────────────


def _windows_gpu() -> Optional[str]:
    import winreg  # type: ignore[import-not-found]

    names = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _WINDOWS_DISPLAY_CLASS) as display_class:
        index = 0
        while True:
            try:
                sub = winreg.EnumKey(display_class, index)
            except OSError:
                break
            index += 1
            if not sub.isdigit():
                continue
            try:
                with winreg.OpenKey(display_class, sub) as adapter:
                    names.append(str(winreg.QueryValueEx(adapter, "DriverDesc")[0]))
            except OSError:
                continue
    real = [name for name in names if name not in _WINDOWS_STAND_INS]
    return (real or names or [None])[0]


# ── the screen ───────────────────────────────────────────────────────────────


def primary_display() -> Optional[Screen]:
    """This machine's primary display in CSS pixels, and its scale; None when it has none."""
    if HOST_OS == "macos":
        return mac_main_display(_mac_displays())
    try:
        from screeninfo import get_monitors

        monitors = get_monitors()
    except Exception:  # nosec
        return None
    if not monitors:
        return None
    monitor = next((m for m in monitors if getattr(m, "is_primary", False)), monitors[0])
    from camoucore.display import _scale_factor

    scale = _scale_factor(monitor)
    return [max(1, int(monitor.width / scale)), max(1, int(monitor.height / scale)), scale]


def _screen(screen: Sequence[Union[int, float]]) -> Screen:
    width, height, scale = int(screen[0]), int(screen[1]), float(screen[2])
    if width < 1 or height < 1 or not 0 < scale <= 8:
        raise ValueError(f"not a screen: {list(screen)}")
    # A whole scale is written as an integer, as the server keys it.
    return [width, height, int(scale) if scale.is_integer() else scale]


def _run(command: List[str]) -> str:
    return subprocess.run(  # nosec
        command, capture_output=True, text=True, check=True, timeout=_RUN_TIMEOUT_S
    ).stdout
