"""This launcher's warning messages and FallbackWarning: its binding of
camoucore.launcher._warnings. The warning channel (LeakWarning,
_warn_from_caller) is camoucore's."""

from camoucore._warnings import LeakWarning, _warn_from_caller  # noqa: F401
from camoucore.launcher import _warnings as _launcher

from . import pkgman
from .product import PRODUCT

MESSAGES = _launcher.LauncherWarnings(PRODUCT, installed_version=lambda: pkgman.installed_verstr())
WARNINGS_DATA = MESSAGES.data


class FallbackWarning(_launcher.FallbackWarning):
    """
    Raised when part of an identity could not be drawn and a substitute was used.
    """

    messages = MESSAGES
