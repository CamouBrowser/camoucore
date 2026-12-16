"""
The fingerprint code every launcher shares: the generator, the OS names, and
the screen and window geometry a BrowserForge record is fitted to before launch.
Each launcher's fingerprints module maps a record into its own config.
"""

import os
from random import randrange
from typing import Any, Dict, Optional, Tuple

# The launchers' OS names, and the short keys the bundled data files use.
OS_KEYS = {'macos': 'mac', 'windows': 'win', 'linux': 'lin'}
OS_NAMES = {key: name for name, key in OS_KEYS.items()}

# fpgen's OS names, from the launchers'.
FPGEN_OS = {'lin': 'Linux', 'linux': 'Linux', 'mac': 'macOS', 'macos': 'macOS',
            'win': 'Windows', 'windows': 'Windows'}

# BrowserForge loads its public data on first use, so the generator is built on
# demand rather than at import: importing a launcher must stay cheap for callers
# who never generate a fingerprint (they passed their own, or a preset).
_FP_GENERATOR = None


def generator() -> Any:
    """BrowserForge's Generator, built on first use and shared by every launcher."""
    global _FP_GENERATOR
    if _FP_GENERATOR is None:
        from camoucore.browserforge_model import load_browserforge

        _FP_GENERATOR = load_browserforge().Generator()
    return _FP_GENERATOR


def host_cpu_count() -> Optional[int]:
    """Logical CPUs this process may actually run on (cgroup/affinity aware)."""
    try:
        return len(os.sched_getaffinity(0)) or None  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return os.cpu_count()


def clamp_window_dimensions(config: Dict[str, Any]) -> None:
    """Enforce inner <= outer <= avail <= screen on BOTH axes.

    The browser faithfully reports whatever we inject, so a generated
    fingerprint that ships e.g. outerWidth > screen.width or innerWidth >
    outerWidth leaks as an impossible geometry. Shrink each level down to its
    container, preserving the chrome delta between outer and inner where
    possible.
    """
    for axis in ('Width', 'Height'):
        screen = config.get(f'screen.{axis.lower()}')
        avail = config.get(f'screen.avail{axis}')
        outer = config.get(f'window.outer{axis}')
        inner = config.get(f'window.inner{axis}')

        # avail must not exceed screen
        if screen and avail and avail > screen:
            config[f'screen.avail{axis}'] = screen
        avail_clamped = config.get(f'screen.avail{axis}', screen)

        # outer must not exceed avail (or screen if avail is unknown)
        outer_cap = avail_clamped if avail_clamped is not None else screen
        if outer and outer_cap and outer > outer_cap:
            chrome = max(0, outer - inner) if inner else 0
            config[f'window.outer{axis}'] = outer_cap
            if inner:
                config[f'window.inner{axis}'] = max(1, outer_cap - chrome)

        # inner must not exceed outer
        outer_clamped = config.get(f'window.outer{axis}', outer)
        inner_now = config.get(f'window.inner{axis}')
        if inner_now and outer_clamped and inner_now > outer_clamped:
            config[f'window.inner{axis}'] = outer_clamped


def clamp_screen_to_display(
    config: Dict[str, Any],
    max_width: Optional[int],
    max_height: Optional[int],
) -> None:
    """Shrink screen.width/height down to the bounds of the real display.

    The Screen bound passed to generate_fingerprint() is dropped when the model
    has nothing that fits it, and a preset or a caller's fingerprint is not
    bounded at all. The launcher sizes the real window to window.outerWidth/outerHeight, so an
    unbounded value renders past the edge of the monitor.

    Keeps the taskbar delta (screen - avail) intact. Callers must run
    clamp_window_dimensions afterwards to cascade the new bounds down to
    avail/outer/inner.
    """
    for axis, cap in (('width', max_width), ('height', max_height)):
        screen = config.get(f'screen.{axis}')
        if not (screen and cap) or screen <= cap:
            continue
        avail_key = 'screen.availWidth' if axis == 'width' else 'screen.availHeight'
        avail = config.get(avail_key)
        config[f'screen.{axis}'] = cap
        if avail:
            config[avail_key] = max(1, cap - max(0, screen - avail))

# Software rasterizers. A VM or headless host reports whatever resolution the
# window manager hands it, so no screen constrains them -- and the sampler
# must never come to *prefer* them, because a software renderer is a far
# stronger "this is a bot" signal than any GPU/screen mismatch.
SOFTWARE_RENDERERS: Tuple[str, ...] = (
    'llvmpipe',
    'Microsoft Basic Render Driver',
    'SwiftShader',
    'Generic Renderer',
)

# The smallest screen mainstream hardware still ships. Netbook-era geometry is a
# tell on its own, whatever GPU sits behind it.
MODERN_SCREEN_FLOOR: Tuple[int, int] = (1366, 768)


def raise_screen_to_modern_floor(config: Dict[str, Any]) -> None:
    """Lift netbook-era screen geometry to something current hardware reports.

    Panels like 1024x600 left production a decade and a half ago, so the
    screen is what has to move: no GPU choice makes that profile look current.

    Keeps the screen-to-avail gap intact; the window box is reconciled by
    clamp_window_dimensions and clamp_window_position, which run after this.
    Call BEFORE clamp_screen_to_display so a genuinely small real monitor
    still wins.
    """
    min_w, min_h = MODERN_SCREEN_FLOOR
    sw = config.get('screen.width')
    sh = config.get('screen.height')
    if not (sw and sh) or (sw >= min_w and sh >= min_h):
        return

    # Measure the gaps before mutating, or they get folded into themselves.
    aw = config.get('screen.availWidth')
    ah = config.get('screen.availHeight')
    gap_w = sw - aw if aw else None
    gap_h = sh - ah if ah else None

    new_w, new_h = max(sw, min_w), max(sh, min_h)
    config['screen.width'] = new_w
    config['screen.height'] = new_h
    if gap_w is not None:
        config['screen.availWidth'] = max(1, new_w - max(0, gap_w))
    if gap_h is not None:
        config['screen.availHeight'] = max(1, new_h - max(0, gap_h))


def handle_screenXY(config: Dict[str, Any], fingerprint: Dict[str, Any]) -> None:
    """
    Helper method to set window.screenY based on the generated screenX value.
    """
    # Skip if manually provided
    if 'window.screenY' in config:
        return
    screen = fingerprint.get('screen') or {}
    window = fingerprint.get('window') or {}
    # Default screenX to 0 if not provided
    screenX = window.get('screenX')
    if not screenX:
        config['window.screenX'] = 0
        config['window.screenY'] = 0
        return

    # If screenX is within [-50, 50], use the same value for screenY
    if screenX in range(-50, 51):
        config['window.screenY'] = screenX
        return

    # The generator thinks the browser is windowed. Randomly generate a screenY.
    screenY = (screen.get('availHeight') or 0) - (window.get('outerHeight') or 0)
    if screenY == 0:
        config['window.screenY'] = 0
    elif screenY > 0:
        config['window.screenY'] = randrange(0, screenY)  # nosec
    else:
        config['window.screenY'] = randrange(screenY, 0)  # nosec


def handle_window_size(fp: Dict[str, Any], outer_width: int, outer_height: int) -> None:
    """
    Helper method to set a custom outer window size, and center it in the screen
    """
    screen = fp.setdefault('screen', {})
    window = fp.setdefault('window', {})

    # Center the window on the screen
    window['screenX'] = (window.get('screenX') or 0) + (
        (screen.get('width') or outer_width) - outer_width
    ) // 2
    window['screenY'] = ((screen.get('height') or outer_height) - outer_height) // 2

    # Update inner dimensions if set
    if window.get('innerWidth'):
        window['innerWidth'] = max(
            outer_width - (window.get('outerWidth') or 0) + window['innerWidth'], 0
        )
    if window.get('innerHeight'):
        window['innerHeight'] = max(
            outer_height - (window.get('outerHeight') or 0) + window['innerHeight'], 0
        )

    # Set outer dimensions
    window['outerWidth'] = outer_width
    window['outerHeight'] = outer_height
