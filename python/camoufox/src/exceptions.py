"""
The exceptions this launcher raises. Most are camoucore's (camoucore.exceptions),
re-exported so a caller catches the same class whichever launcher raised it;
the ones named for this launcher or its engine are defined here.
"""

from camoucore.exceptions import (  # noqa: F401 -- part of this package's API
    AmbiguousGpuSelection,
    BrowserNotInstalled,
    CannotExecuteXorg,
    CannotExecuteXvfb,
    CannotFindXorg,
    CannotFindXvfb,
    CorruptedDownload,
    FpgenModelError,
    GpuDisplayError,
    GpuNotFound,
    GpuSoftwareFallback,
    GpuVtTakeover,
    InvalidAddonPath,
    InvalidIP,
    InvalidLocale,
    InvalidOS,
    InvalidPropertyType,
    InvalidProxy,
    LocaleError,
    MissingRelease,
    NoGpuFound,
    NotInstalledGeoIPExtra,
    ProfileDirectoryError,
    UnknownIPLocation,
    UnknownLanguage,
    UnknownProperty,
    UnknownTerritory,
    UnsupportedArchitecture,
    UnsupportedOS,
    UnsupportedVersion,
    VirtualDisplayError,
    VirtualDisplayNotSupported,
)


class NonFirefoxFingerprint(Exception):
    """
    Raised when a passed fingerprint is not a Firefox fingerprint.
    """

    ...


class CamoufoxNotInstalled(BrowserNotInstalled):
    """
    Raised when camoufox is not installed.
    """

    ...
