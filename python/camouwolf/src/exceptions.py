"""
The exceptions this launcher raises. Most are camoucore's (camoucore.exceptions),
re-exported so a caller catches the same class whichever launcher raised it;
the ones named for this launcher or its engine are defined here.
"""

from camoucore.exceptions import *  # noqa: F401,F403 -- every one of them is part of this module's API
from camoucore.exceptions import BrowserNotInstalled


class NonChromeFingerprint(Exception):
    """
    Raised when a passed fingerprint is not a Chrome fingerprint.
    """

    ...


class CamouwolfNotInstalled(BrowserNotInstalled):
    """
    Raised when camouwolf is not installed.
    """

    ...


class IncoherentIdentity(ValueError):
    """
    Raised when the identity contradicts itself in a way a page can read, such
    as a user agent and client hints naming different operating systems.
    """

    ...


class UnsupportedOSSpoof(ValueError):
    """
    Raised when the identity claims an OS this host cannot pass for.
    """

    ...


class ProNotAvailable(ValueError):
    """
    Raised when an option needs Camouwolf Pro, which is not released yet.
    """

    ...
