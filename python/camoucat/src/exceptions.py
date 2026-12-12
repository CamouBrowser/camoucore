"""
The exceptions this launcher raises. Most are camoucore's (camoucore.exceptions),
re-exported so a caller catches the same class whichever launcher raised it;
the ones named for this launcher or its engine are defined here.
"""

from camoucore.exceptions import *  # noqa: F401,F403 -- every one of them is part of this module's API
from camoucore.exceptions import BrowserNotInstalled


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
