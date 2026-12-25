"""BrowserForge's generator behind the launchers' historical fingerprint shape.

The launchers still have a large, well-tested mapping layer for the values the
browser consumes. This module keeps that layer independent of the distribution
format by translating BrowserForge's complete node map into the nested shape it
already accepts. No fpgen package or model is loaded here.
"""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import os
from browserforge import Dataset
from browserforge import Generator as BrowserForgeGenerator
from browserforge import InvalidConstraints, InvalidNode, RestrictiveConstraints, Rng
from browserforge.headers import Browser


class TraceResult:
    """The value/probability pair shape used by the launcher's mapping code."""

    __slots__ = ("value", "probability")

    def __init__(self, value: Any, probability: float) -> None:
        self.value = value
        self.probability = probability


def _browser_name(browser: Any) -> Any:
    if isinstance(browser, str):
        return browser.lower()
    if isinstance(browser, (tuple, list, set, frozenset)):
        return type(browser)(_browser_name(item) for item in browser)
    return browser


def _os_name(os: Any) -> Any:
    names = {"windows": "windows", "win": "windows", "macos": "macos", "mac": "macos",
             "linux": "linux", "lin": "linux", "android": "android", "ios": "ios"}
    if isinstance(os, str):
        return names.get(os.lower(), os.lower())
    if isinstance(os, (tuple, list, set, frozenset)):
        return type(os)(_os_name(item) for item in os)
    return os


# Navigator values BrowserForge 2 keeps under their navigator. name; the rest are bare (userAgent).
_NAVIGATOR_NODES = frozenset({"languages", "language", "cookieEnabled"})


def _path(path: str) -> str:
    if path == "gpu":
        return "videoCard"
    if path.startswith("gpu."):
        return "videoCard." + path[4:]
    head = path.partition(".")[0]
    if head in _NAVIGATOR_NODES:
        return "navigator." + path
    if path.startswith("navigator."):
        name = path[10:]
        return path if name.partition(".")[0] in _NAVIGATOR_NODES else name
    if path == "allFonts":
        return "fonts"
    return path


def _conditions(conditions: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    return {_path(name): value for name, value in (conditions or {}).items() if name != "__evidence__"}


def _screen_and_window(nodes: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    source = nodes.get("screen") if isinstance(nodes.get("screen"), dict) else {}
    screen_keys = (
        "availHeight", "availWidth", "availTop", "availLeft", "colorDepth", "height", "pixelDepth", "width"
    )
    window_keys = ("outerHeight", "outerWidth", "innerHeight", "innerWidth", "screenX", "devicePixelRatio")
    screen = {key: source.get(key) for key in screen_keys if key in source}
    window = {key: source.get(key) for key in window_keys if key in source}
    if "window.screenY" in nodes:
        window["screenY"] = nodes["window.screenY"]
    return screen, window


def _devices(nodes: Mapping[str, Any]) -> Any:
    devices = nodes.get("devices")
    if devices is not None:
        return devices
    observed = nodes.get("multimediaDevices")
    if not isinstance(observed, dict):
        return None
    # Counted by each device's kind (audioinput...), as `devices` is: the groups are named micros,
    # speakers and webcams.
    counts: Dict[str, int] = {}
    for value in observed.values():
        for device in value if isinstance(value, list) else ():
            kind = device.get('kind') if isinstance(device, dict) else None
            if kind:
                counts[kind] = counts.get(kind, 0) + 1
    return counts


def to_fpgen_shape(fingerprint: Any) -> Dict[str, Any]:
    """Convert one BrowserForge fingerprint to the launcher's input shape."""
    nodes = fingerprint.nodes
    screen, window = _screen_and_window(nodes)
    navigator_names = (
        "userAgent", "userAgentData", "appCodeName", "appName", "appVersion", "doNotTrack",
        "extraProperties", "maxTouchPoints", "oscpu", "webdriver", "deviceMemory", "product",
        "productSub", "hardwareConcurrency", "vendor", "vendorSub", "platform",
    )
    navigator = {name: nodes.get(name) for name in navigator_names if name in nodes}
    languages = nodes.get("navigator.languages")
    if languages is not None:
        navigator["languages"] = languages
    language = nodes.get("navigator.language")
    if language is not None:
        navigator["language"] = language
    result: Dict[str, Any] = {
        "navigator": navigator,
        "screen": screen,
        "window": window,
        "gpu": nodes.get("videoCard"),
        "webgl": nodes.get("webgl"),
        "webgl2": nodes.get("webgl2"),
        "gpuInfo": nodes.get("gpuInfo"),
        "allFonts": nodes.get("fonts") or [],
        "voices": nodes.get("voices"),
        "devices": _devices(nodes),
    }
    for name in (
        "drm", "permissions", "mediaDecoderSupport", "mediaCapabilities", "mimeTypes", "rtcCapabilities",
        "windowFeatures", "cssFeatures", "baseFonts", "systemStyles", "document", "audio.context",
        "webAssemblySimd", "memory.jsHeapSizeLimit", "defaultCS", "webauthnCapabilities", "intl", "intl.locale",
        "network.headerOrder", "network.navigationHeaderOrder", "network.http2", "network.http3",
        "network.quic.ja4", "network.tls.ja4", "cpu.arch", "cpu.tier", "gpu.class", "gpu.model", "display.hz",
    ):
        if name in nodes:
            result[name] = nodes[name]
    return result


_DATASETS: Dict[Optional[str], Any] = {}


def _dataset() -> Any:
    """The installed model (or $BROWSERFORGE_DATA's), loaded once: a launch builds many generators,
    and loading the model is most of what building one costs."""
    key = os.environ.get('BROWSERFORGE_DATA')
    if key not in _DATASETS:
        _DATASETS[key] = Dataset.load(None)
    return _DATASETS[key]


# Both launchers are desktop browsers. BrowserForge records phones and tablets too (Firefox on
# Android is ~7% of its Firefox), and an unconstrained draw claims one.
DEVICE = 'desktop'


class Generator:
    """A small compatibility surface over :class:`browserforge.Generator`.

    Draws and traces cover every kind of GPU BrowserForge publishes (gpu="any"): the launchers
    choose themselves between a real GPU and the software renderer a host really draws with
    (plan_rendering), as they did with fpgen.
    """

    def __init__(self, seed: Optional[int] = None) -> None:
        self._generator = BrowserForgeGenerator(_dataset(), seed=seed)
        self._seeded = seed is not None

    def _reseed(self) -> None:
        # fpgen drew from the random module, so random.seed() made a launch reproducible, and the
        # TypeScript launchers draw the same through python-random. Without a seed of its own,
        # each draw is seeded from that generator (BrowserForge seeds are below 2**53).
        if not self._seeded:
            self._generator.rng = Rng(random.getrandbits(53))

    def generate(self, *, browser: Any = None, os: Any = None, conditions: Optional[Mapping[str, Any]] = None,
                 screen: Any = None, **kwargs: Any) -> Dict[str, Any]:
        merged = dict(conditions or {})
        if screen is not None and not hasattr(screen, "is_set"):
            merged["screen"] = screen
        merged.update(kwargs)
        self._reseed()
        fingerprint = self._generator.generate(
            browser=_browser_name(browser), os=_os_name(os), conditions=_conditions(merged),
            screen=screen if hasattr(screen, "is_set") else None, device=DEVICE, gpu="any",
        )
        return to_fpgen_shape(fingerprint)

    def trace(self, *, target: str, browser: Any = None, os: Any = None,
              conditions: Optional[Mapping[str, Any]] = None, **kwargs: Any) -> List[TraceResult]:
        target = _path(target)
        merged = dict(conditions or {})
        merged.update(kwargs)  # fpgen took conditions as keywords too: trace(target=..., **{'navigator.x': v})
        try:
            values = self._generator.trace(
                target, browser=_browser_name(browser), os=_os_name(os), conditions=_conditions(merged),
                device=DEVICE, gpu="any",
            )
        except InvalidNode:
            return []
        # A device with no value for the target (no WebGL, so no GPU) is no value to choose: fpgen never
        # returned one. The rest keep their relative weights.
        return [TraceResult(value, probability) for value, probability in values if value is not None]


_RUNTIME = SimpleNamespace(
    Browser=Browser,
    Generator=Generator,
    InvalidConstraints=InvalidConstraints,
    RestrictiveConstraints=RestrictiveConstraints,
)


def load_browserforge() -> Any:
    """Return the BrowserForge runtime, preserving the old lazy-load boundary."""
    return _RUNTIME


def ensure_browserforge_data() -> None:
    """Load the installed public model so the fetch command verifies its data."""
    BrowserForgeGenerator()
