"""
Exceptions raised by camoucore. Each launcher re-exports them from its own
exceptions module, so a caller catches the same class either way.
"""

from typing import Any, Dict, Optional


class CorruptedDownload(Exception):
    """
    Raised when a downloaded asset does not match its expected sha256 digest.
    """

    ...


class UnsupportedOS(Exception):
    """
    Raised when the OS is not supported.
    """

    ...


class LocaleError(Exception):
    """
    Raised when the locale is invalid.
    """

    ...


class InvalidIP(Exception):
    """
    Raised when an IP address is invalid.
    """

    ...


class InvalidProxy(Exception):
    """
    Raised when a proxy is invalid.
    """

    ...


class UnknownIPLocation(LocaleError):
    """
    Raised when the location of an IP is unknown.
    """

    ...


class InvalidLocale(LocaleError):
    """
    Raised when the locale input is invalid.
    """

    @classmethod
    def invalid_input(cls, locale: str) -> 'InvalidLocale':
        return cls(
            f"Invalid locale: '{locale}'. Must be either a region, language, "
            "language-region, or language-script-region."
        )


class UnknownTerritory(InvalidLocale):
    """
    Raised when the territory is unknown.
    """

    ...


class UnknownLanguage(InvalidLocale):
    """
    Raised when the language is unknown.
    """

    ...


class NotInstalledGeoIPExtra(ImportError):
    """
    Raised when the maxminddb module is not installed.
    """

    ...


class VirtualDisplayError(Exception):
    """
    Raised when there is an error with the virtual display.
    """

    ...


class CannotFindXvfb(VirtualDisplayError):
    """
    Raised when Xvfb cannot be found.
    """

    ...
    pass


class CannotExecuteXvfb(VirtualDisplayError):
    """
    Raised when Xvfb cannot be executed.
    """

    ...


class VirtualDisplayNotSupported(VirtualDisplayError):
    """
    Raised when the user tried to use a virtual display on a non-Linux OS.
    """

    ...


class FpgenModelError(RuntimeError):
    """Deprecated: fpgen's model is gone, and BrowserForge, which ships its model, never raises this.
    Kept so code that catches it still imports."""

    ...


# The launchers' own errors, raised by the launcher code they share
# (camoucore.launcher) or by both launchers alike. Each launcher re-exports them
# from its exceptions module.


class BrowserNotInstalled(FileNotFoundError):
    """
    Raised when the launcher's browser is not installed. Each launcher raises
    its own subclass, named for it (CamoucatNotInstalled, ...).
    """

    ...


class UnsupportedVersion(Exception):
    """
    Raised when the browser executable is outdated.
    """

    ...


class MissingRelease(Exception):
    """
    Raised when a required GitHub release asset is missing.
    """

    ...


class UnsupportedArchitecture(Exception):
    """
    Raised when the architecture is not supported.
    """

    ...


class InvalidPropertyType(Exception):
    """
    Raised when the property type is invalid.
    """

    ...


class InvalidAddonPath(FileNotFoundError):
    """
    Raised when the addon path is invalid.
    """

    ...


class InvalidOS(ValueError):
    """
    Raised when the target OS is invalid.
    """

    ...


class UnsupportedOSSpoof(ValueError):
    """
    Raised when the identity claims an OS this machine's browser cannot render as.
    """

    ...


class GpuDisplayError(VirtualDisplayError):
    """
    Raised when the headless='virtual-gpu' display cannot be used.
    """

    ...


class NoGpuFound(GpuDisplayError):
    """
    Raised when no GPU render node with a PCI address is found.
    """

    ...


class AmbiguousGpuSelection(GpuDisplayError):
    """
    Raised when several GPUs match, or several exist and none was named.
    """

    ...


class GpuNotFound(GpuDisplayError):
    """
    Raised when the GPU selector matches no GPU.
    """

    ...


class CannotFindXorg(GpuDisplayError):
    """
    Raised when Xorg cannot be found.
    """

    ...


class CannotExecuteXorg(GpuDisplayError):
    """
    Raised when Xorg cannot be started, or exits right after starting.
    """

    ...


class GpuVtTakeover(GpuDisplayError):
    """
    Raised when the Xorg server switched the active console VT.
    """

    ...


class GpuSoftwareFallback(GpuDisplayError):
    """
    Raised when the browser on a GPU display never rendered on the GPU.
    """

    ...


class ProfileDirectoryError(RuntimeError):
    """Raised when the browser's required runtime directory cannot be prepared."""

    ...


class UnknownProperty(KeyError):
    """
    Raised when the launcher writes a config key the browser's properties.json
    does not declare. A launcher may raise it only in strict mode
    (<LAUNCHER>_STRICT_CONFIG=1) and otherwise report and skip the key, so a
    newer library still launches an older build.
    """

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ''


class ProError(Exception):
    """
    Raised when a Pro browser cannot start a session. `code` is the API's stable
    error code, `message` its explanation, and `resolution_url` the page that
    fixes it, when there is one.
    """

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        status: Optional[int] = None,
        resolution_url: Optional[str] = None,
        retry_after: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(f"{message} {resolution_url}" if resolution_url else message)
        self.message = message
        self.code = code
        self.status = status
        self.resolution_url = resolution_url
        self.retry_after = retry_after
        self.details = details or {}


class NotSignedIn(ProError):
    """
    Raised when there is no Pro key, or the API does not accept it.
    """


class InvalidRequest(ProError):
    """
    Raised when the API rejects the lease request itself.
    """


class WalletEmpty(ProError):
    """
    Raised when the account's wallet cannot pay for what the launch asked for:
    a managed proxy, or a static IP's first month. Top up, or turn on auto-refill.
    """


class PlanRequired(ProError):
    """
    Raised when the launch asks for a feature the account's plan does not
    include. `details["feature"]` names it.
    """


class TopupRequired(ProError):
    """
    Raised when an account that has never added credits creates its first
    profile.
    """


class AccountSuspended(ProError):
    """
    Raised when the account is suspended.
    """


class BuildNotAllowlisted(ProError):
    """
    Raised when the browser is not a published Pro release, or has been revoked.
    """


class LeaseLimitReached(ProError):
    """
    Raised when every concurrent browser the plan includes is already running.
    """


class CapabilityMismatch(ProError):
    """
    Raised when this machine cannot present the requested identity.
    """


class RateLimited(ProError):
    """
    Raised when the API is still refusing for rate after the retries.
    """


class ProUnavailable(ProError):
    """
    Raised when the Pro API cannot be reached, or fails, after the retries.
    """


class ProfileMismatch(ProError):
    """
    Raised when the profile exists with another OS, warm plan or managed proxy
    than the launch asked for.
    """


class StatePoolSealed(ProError):
    """
    Raised when a profile's state is sealed for the warm pool, so this machine
    cannot sync it.
    """


class EgressUnavailable(ProError):
    """
    Raised when no exit of the managed proxy's provider matches the launch's
    network and country. `details["available_classes"]` lists what it can serve.
    """


class TargetUnavailable(ProError):
    """
    Raised when the provider has no exit on the region, city, ISP or ASN asked
    for, or no static IP in stock on it. `details["listing"]` is the API route
    to choose from.
    """


class GpuLimitReached(ProError):
    """
    Raised when every remote GPU the plan includes is in use. Retry after
    `retry_after`.
    """


class GpuUnavailable(ProError):
    """
    Raised when no remote GPU can serve a Windows identity now. Retry after
    `retry_after`.
    """


class ProClockSkew(ProError):
    """
    Raised when this machine's clock is so far from the API's that a fresh lease
    would look expired to the browser.
    """

    def __init__(self, skew: float, title: str) -> None:
        super().__init__(
            f"This machine's clock is {skew:+.0f} s off the {title} Pro API's. Lease expiry "
            "is evaluated on this machine's clock; fix NTP.",
            code="clock_skew",
        )
        self.skew = skew


class LeaseRefused(ProError):
    """
    Raised when a Pro browser refuses the lease it was started with.
    """

    def __init__(self, reason: str, title: str) -> None:
        super().__init__(f"The browser refused its {title} Pro lease ({reason}).", code="lease_refused")
        self.reason = reason
