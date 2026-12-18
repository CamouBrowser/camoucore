"""
The exceptions this launcher raises. Most are camoucore's (camoucore.exceptions),
re-exported so a caller catches the same class whichever launcher raised it;
the ones named for this launcher or its engine are defined here.
"""

from typing import Any, Dict, Optional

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


class ProError(Exception):
    """
    Raised when Camoucat Pro cannot start a session. `code` is the API's stable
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
    Raised when there is no Camoucat Pro key, or the API does not accept it.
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
    Raised when the browser is not a published Camoucat Pro release, or has been
    revoked.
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
    Raised when the Camoucat Pro API cannot be reached, or fails, after the
    retries.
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
    to choose from; `camoucat.proxies.proxy_targets` reads it.
    """


class GpuLimitReached(ProError):
    """
    Raised when every remote GPU the plan includes is in use. Retry after
    `retry_after`, or launch with `gpu=False` to render on this machine.
    """


class GpuUnavailable(ProError):
    """
    Raised when no remote GPU can serve a Windows identity now. Retry after
    `retry_after`, or launch with `gpu=False` to render on this machine.
    """


class UpdateRefused(ProError):
    """
    Raised when a newer Camoucat Pro release is published and what was served
    for it is not the release the API signed. Nothing is installed.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code="update_refused")


class ProClockSkew(ProError):
    """
    Raised when this machine's clock is so far from the API's that a fresh lease
    would look expired to the browser.
    """

    def __init__(self, skew: float) -> None:
        super().__init__(
            f"This machine's clock is {skew:+.0f} s off the Camoucat Pro API's. Lease expiry "
            "is evaluated on this machine's clock; fix NTP.",
            code="clock_skew",
        )
        self.skew = skew


class LeaseRefused(ProError):
    """
    Raised when a Camoucat Pro browser refuses the lease it was started with.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"The browser refused its Camoucat Pro lease ({reason}).", code="lease_refused")
        self.reason = reason
