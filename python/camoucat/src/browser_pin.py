"""
The browser build this copy of the library was released with: this launcher's
binding of camoucore.launcher.browser_pin, which says how the pin is chosen.
"""

from typing import Any, Dict

from camoucore.launcher.browser_pin import (  # noqa: F401 -- part of this module's API
    BrowserPin,
    BrowserPins,
    is_explicit_choice,
    matches,
)

from .product import PRODUCT


def _load_config() -> Dict[str, Any]:
    # pkgman imports this module.
    from .pkgman import PKGMAN

    return PKGMAN.multiversion.load_config()


PINS = BrowserPins(PRODUCT, _load_config)

# The driver's own pin, and the packages the browser repository ships its pin in.
PIN_FILE = PINS.own_file
WRAPPER_PIN_PACKAGES = PINS.wrapper_packages

pin_file = PINS.pin_file
load_pin = PINS.load_pin
effective_pin = PINS.effective_pin
warn_if_unpaired = PINS.warn_if_unpaired
