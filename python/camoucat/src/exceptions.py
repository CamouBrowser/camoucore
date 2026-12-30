"""
The exceptions this launcher raises. Most are camoucore's (camoucore.exceptions),
re-exported so a caller catches the same class whichever launcher raised it;
the ones named for this launcher or its engine are defined here.
"""

from camoucore.exceptions import *  # noqa: F401,F403 -- every one of them is part of this module's API
from camoucore.exceptions import BrowserNotInstalled, ProError


class NonFirefoxFingerprint(Exception):
    """
    Raised when a passed fingerprint is not a Firefox fingerprint.
    """

    ...


class CamoucatNotInstalled(BrowserNotInstalled):
    """
    Raised when Camoucat is not installed.
    """

    ...


# Its name before Camoufox became Camoucat.
CamoufoxNotInstalled = CamoucatNotInstalled


class ProNotLaunched(ValueError):
    """
    Raised when a Camoucat Pro option, a Pro build or a Pro command is used
    without a Camoucat Pro key (pro_key, CAMOUCAT_PRO_KEY, or `camoucat login`).
    The message says what asked for Pro, and where the waitlist is.
    """

    def __init__(self, what: str) -> None:
        from .pro import WAITLIST

        self.what = what
        super().__init__(f"{what} {WAITLIST}")


class UpdateRefused(ProError):
    """
    Raised when a newer Camoucat Pro release is published and what was served
    for it is not the release the API signed. Nothing is installed.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code="update_refused")
