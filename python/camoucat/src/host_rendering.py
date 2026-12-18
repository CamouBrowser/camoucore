"""What this machine renders, and covering it when the identity claims another machine.

A page can draw a canvas or a WebGL scene and read the pixels back, and those
pixels come from the real OS, driver and GPU whatever the identity claims. An
identity on the host's own OS that names no GPU claims none: the browser
reports its own GPU, which its pixels agree with (native). An identity on
another OS, or naming a GPU, cannot agree, so its canvas readback is replaced
with random data, as privacy.resistFingerprinting does in LibreWolf, Tor
Browser and Mullvad Browser. Stock Firefox does not do that.
WebGPU hands the page the host's adapter, so a native identity keeps it and an
identity claiming a GPU gets none.
"""

from typing import Any, Dict, Mapping

from camoucore.launcher.host_rendering import Gpu  # noqa: F401 -- part of this module's API

BASELINE_OVERRIDES_PREF = 'privacy.baselineFingerprintingProtection.overrides'

# The canvas targets privacy.resistFingerprinting turns on, and only those:
# readback without the site's permission returns random data.
CANVAS_PLACEHOLDER_TARGETS = (
    '+CanvasImageExtractionPrompt',
    '+CanvasExtractionBeforeUserInputIsBlocked',
    '+CanvasExtractionFromThirdPartiesIsBlocked',
)

# The downloadable blocklist's pref for WebGPU and its nsIGfxInfo statuses
# (widget/GfxInfoFeatureStatusDefs.inc). A blocked device resolves
# requestAdapter() to null, as on a machine whose GPU Firefox blocks.
WEBGPU_BLOCKLIST_PREF = 'gfx.blacklist.webgpu'
FEATURE_STATUS_OK = 1
FEATURE_BLOCKED_DEVICE = 4


def add_canvas_placeholder(prefs: Dict[str, Any]) -> None:
    """Turn on the canvas placeholder, keeping any baseline overrides already set."""
    overrides = [o for o in str(prefs.get(BASELINE_OVERRIDES_PREF) or '').split(',') if o]
    prefs[BASELINE_OVERRIDES_PREF] = ','.join(overrides + list(CANVAS_PLACEHOLDER_TARGETS))


def has_canvas_placeholder(prefs: Mapping[str, Any]) -> bool:
    return CANVAS_PLACEHOLDER_TARGETS[0] in str(prefs.get(BASELINE_OVERRIDES_PREF) or '')


def set_webgpu(prefs: Dict[str, Any], target_os: str, gpu: Gpu) -> None:
    """Expose navigator.gpu where Firefox on the claimed device has it, with no
    adapter: an identity that claims `gpu` claims a GPU other than the one the
    host's adapter describes (a native identity, which claims none, is left to
    the browser and never comes here).

    Firefox enables WebGPU on Windows and on Apple Silicon Macs only
    (dom.webgpu.enabled in StaticPrefList.yaml). The host's adapter would
    contradict the claimed GPU, so requestAdapter() returns null, as Windows
    Firefox does on the Microsoft Basic Render Driver. The status is written
    either way, because a persistent profile saves it and the next startup
    reads it. Prefs the caller set are kept.
    """
    enabled = prefs.setdefault('dom.webgpu.enabled', target_os == 'win' or (target_os == 'mac' and gpu[0] == 'Apple'))
    if enabled:
        prefs.setdefault(WEBGPU_BLOCKLIST_PREF, FEATURE_BLOCKED_DEVICE)
