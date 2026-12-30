"""
Camoucat Pro: signing in, and the session lease a Pro build starts with.

The lease itself is camoucore.launcher.pro, bound to this launcher here. This
module adds what only Camoucat has: the device sign-in, the gate before Pro
opens, which identities Pro supports on this machine, and what a host profile's
browser reports of it. See docs/pro.md.
"""

import logging
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from camoucore.launcher import pro as core
from camoucore.launcher.pro import (  # noqa: F401 -- part of this module's API
    CREDENTIALS,
    DEFAULT_API,
    HEARTBEAT_BACKOFF_S,
    HEARTBEAT_TIMEOUT_S,
    HOST_OS,
    KEY_PREFIX,
    LEASE_FILE_ENV,
    MINT_RETRY_S,
    PROFILE_POLL_S,
    PROFILE_WAIT_S,
    REFUSAL,
    RELEASE_TIMEOUT_S,
    SECTIONS,
    SKEW_REFUSE_S,
    SKEW_WARN_S,
    STALE_LEASE_S,
    TARGET_OS,
    UNREACHABLE_WARN_S,
    Pro,
    ProBuild,
    ProSession,
    host_fingerprint_of,
    lease_file_bytes,
    masked,
    read_build,
    refusal,
    token_fields,
    write_private,
)

from .exceptions import NotSignedIn, ProError, ProNotLaunched, ProUnavailable
from .gpudisplay import GpuDisplay
from .product import PRODUCT

# The launcher's environment variables: CAMOUCAT_PRO_API, and when that is not
# set the old name's CAMOUFOX_PRO_API (_env, Product.getenv).
API_ENV = PRODUCT.env_var("PRO_API")
KEY_ENV = PRODUCT.env_var("PRO_KEY")
PROFILE_WAIT_ENV = PRODUCT.env_var("PRO_PROFILE_WAIT")
# Where a Pro build reads its remote-rendering lease from, when the lease grants one.
RENDER_FILE_ENV = "RENDERFARM_FIREFOX_CONFIG"
# Set by a launch with farm_gpu=False: the Pro build then draws WebGL, WebGPU and
# canvas on this machine's GPU, and does not refuse to start for drawing an
# identity whose GPU is not the farm's.
RENDER_LOCAL_PREF = "camoufox.pro.render_local"
# The same API under its name before 2026-12-20, which it still answers to: a Pro
# build from before then names it in its pro-build.json.
FORMER_APIS = ("https://api.camoufox.com",)

OS_CODE = {name: code for code, name in TARGET_OS.items()}
_OS_TITLE = {"win": "Windows", "mac": "macOS", "lin": "Linux"}

log = logging.getLogger("camoucat.pro")


def _env(variable: str) -> str:
    """The launcher's environment variable `variable`, or an old name's (Product.getenv)."""
    return PRO.env(variable.removeprefix(f"{PRODUCT.name.upper()}_"))


# ── the lease ────────────────────────────────────────────────────────────────


class Lease(core.Lease):
    """A lease that also reports, for a host profile, what its browser presents of this machine."""

    # Whether this lease has reported what its browser observed (a host profile's, once).
    observed_reported = False
    _observed_thread: Optional[threading.Thread] = None

    def heed(self, notices: Any) -> None:
        from .proxy_session import log_notices

        log_notices(notices)
        warn_host_notices(notices)

    @property
    def host_profile(self) -> bool:
        """Whether the lease holds a host profile: one whose hardware is this machine's (SPEC-PROFILES § 13)."""
        return (self.grants.get("profile") or {}).get("hardware") == "host"

    def report_observed(self, observed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Report once what the host profile's browser presents (PUT /leases/{id}/observed), and warn
        of the answer's notices. A failure is logged, never raised: the profile works the same
        without it. Returns the answer, or None.
        """
        if self.observed_reported or not self.lease_id or self._released:
            return None
        self.observed_reported = True
        try:
            answer = self.api(
                "PUT", f"/api/v1/leases/{self.lease_id}/observed", observed_body(observed), timeout=OBSERVED_TIMEOUT_S
            )
        except ProError as error:
            if error.code in ("observed_already_reported", "not_a_host_profile"):
                log.debug("camoucat-pro: observed hardware not recorded: %s", error)
            else:
                log.warning("camoucat-pro: could not report what this host profile's browser presents: %s", error)
            return None
        except Exception as error:  # nosec
            log.warning("camoucat-pro: could not report what this host profile's browser presents: %s", error)
            return None
        log.debug("camoucat-pro: observed hardware reported (stored on the profile: %s)", answer.get("stored"))
        self.heed(answer.get("notices"))
        return answer

    @property
    def observing(self) -> bool:
        """Whether what the browser presents is reported, or being reported: once per lease."""
        return self.observed_reported or self._observed_thread is not None

    def report_in_background(self, read: Dict[str, Any]) -> None:
        """report_observed() off the caller's thread; close() waits for it before ending the lease."""
        self._observed_thread = threading.Thread(
            target=self.report_observed, args=(read,), name="camoucat-pro-observed", daemon=True
        )
        self._observed_thread.start()

    def close(self) -> None:
        # A report still in flight goes first: the lease it names ends below.
        reporting = self._observed_thread
        if reporting is not None and reporting is not threading.current_thread():
            reporting.join(OBSERVED_TIMEOUT_S)
        super().close()


PRO = Pro(PRODUCT, sign_in=f"run `{PRODUCT.name} login`, or set {KEY_ENV}", lease=Lease)
NOT_SIGNED_IN = PRO.not_signed_in
_LIVE = PRO.live

api_base = PRO.api_base
client_name = PRO.client_name
credential_path = PRO.credential_path
stored_key = PRO.stored_key
resolve_key = PRO.resolve_key
store_key = PRO.store_key
forget_key = PRO.forget_key
_error = PRO.error
call = PRO.call
post = PRO.post
profile_wait_s = PRO.profile_wait_s
clean_stale_leases = PRO.clean_stale_leases
lease_dir = PRO.lease_dir
host_fingerprint = PRO.host_fingerprint
served_gpus = PRO.served_gpus
acquire = PRO.acquire
launch_failed = PRO.launch_failed
attach_lease = PRO.attach_lease
_release_all = PRO.release_all


def claim(options: Dict[str, Any], display: Any = None) -> Optional[Any]:
    """
    The lease or managed proxy session opened for these options,
    taken by the browser about to launch with them on `display`. None for a stock
    build with no session.
    """
    lease = PRO.claim(options)
    if lease is None:
        from .proxy_session import claim as claim_proxy
        return claim_proxy(options)
    # The farm draws a farm lease's frames, so a local GPU display would only contradict them.
    if lease.grants.get("gpu") and isinstance(display, GpuDisplay):
        lease.release("error")
        raise ValueError(
            "headless='virtual-gpu' renders on this machine's GPU, and this Camoucat Pro lease renders on a "
            "remote GPU. Pass farm_gpu=False to render locally, or headless='virtual' to let the remote GPU draw."
        )
    return lease


# ── before Pro opens ─────────────────────────────────────────────────────────

# What anyone without a key is told when they ask for a Pro feature. Pro is run
# for people who hold a key; for everyone else every Pro option, a Pro build and
# the Pro commands stop here, before anything is downloaded or asked of an API.
WAITLIST = "We will be launching soon! Please join the waitlist here: camoubrowser.com"


def has_key(explicit: Optional[str] = None) -> bool:
    """Whether a key is at hand: `pro_key`, CAMOUCAT_PRO_KEY, or the one `camoucat login` stored.
    Only looked at; whether the API takes it is the API's to say."""
    return bool(explicit or _env(KEY_ENV) or PRO.stored_key())


def missing_key(what: str) -> ProNotLaunched:
    return ProNotLaunched(
        f"{what} needs a {PRODUCT.title} Pro key, and none was given (pro_key or "
        f"{KEY_ENV}) or stored by `{PRODUCT.name} login`."
    )


def require_key(what: str, explicit: Optional[str] = None) -> None:
    """Raise ProNotLaunched, naming `what` asked for Pro, unless a key is at hand."""
    if not has_key(explicit):
        raise missing_key(what)


def may_sign_in(build: Optional["ProBuild"] = None) -> bool:
    """Whether `camoucat login` runs: for a Pro build, a process pointed at a
    Pro API (CAMOUCAT_PRO_API), or someone who already holds a key."""
    return build is not None or bool(_env(API_ENV)) or has_key()


# ── the identity's OS ────────────────────────────────────────────────────────


def host_os_code() -> str:
    """This machine's OS as a lease names an identity's: 'lin', 'mac' or 'win'."""
    return OS_CODE.get(HOST_OS, HOST_OS)


def identity_oses(host: Optional[str] = None) -> List[str]:
    """The identity OSes (as `os` takes them) Pro supports on this machine
    (identity_supported), its own first. A Pro launch that leaves `os` out draws
    from these."""
    host = host or host_os_code()
    return [TARGET_OS[code] for code in dict.fromkeys([host, "win"]) if identity_supported(code, host)]


def identity_supported(target_os: str, host: Optional[str] = None) -> bool:
    """
    Whether Pro supports an identity of `target_os` ('win', 'mac', 'lin') on
    this machine: its own OS, which it renders as that OS does, or Windows,
    which Pro draws on a Linux or Windows machine. A Mac supports macOS only:
    it renders on its own GPU, and the render farm is not reached from a Mac.
    Any other identity still launches, as it does on a standard build
    (warn_identity_os), rendered here.
    """
    host = host or host_os_code()
    return target_os == host or (target_os == "win" and host != "mac")


def farm_by_default(target_os: str, host: Optional[str] = None) -> bool:
    """
    Whether a Pro launch that leaves farm_gpu unset renders on the render farm:
    only a Windows identity (the one the farm draws) launched from Linux. On a
    Mac or a Windows machine, and for any other identity, it renders here.
    """
    host = host or host_os_code()
    return host == "lin" and target_os == "win"


def check_farm_gpu(farm_gpu: Optional[bool], host: Optional[str] = None) -> None:
    """Raise ValueError for farm_gpu=True on a Mac: Pro on a Mac renders on its own GPU."""
    host = host or host_os_code()
    if farm_gpu is True and host == "mac":
        raise ValueError(
            f"farm_gpu=True asks for the render farm, which is not available from a Mac: {PRODUCT.title} Pro "
            "on a Mac renders on the Mac's own GPU. Leave farm_gpu out, or pass farm_gpu=False."
        )


def warn_identity_os(
    target_os: str, host: Optional[str] = None, i_know_what_im_doing: Optional[bool] = None
) -> bool:
    """
    Warn (LeakWarning) when Pro does not support an identity of `target_os` on
    this machine, and return whether it does. An unsupported identity is launched
    all the same, with this machine's rendering, as a standard build launches it.
    """
    host = host or host_os_code()
    if identity_supported(target_os, host):
        return True
    from ._warnings import WARNINGS_DATA, LeakWarning

    LeakWarning.warn(
        WARNINGS_DATA["pro_cross_os"].format(
            identity=_OS_TITLE.get(target_os, target_os), host=_OS_TITLE.get(host, host)
        ),
        i_know_what_im_doing,
    )
    return False


# ── sign-in: RFC 8628's device flow ──────────────────────────────────────────


def login(
    echo: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    build: Optional["ProBuild"] = None,
) -> Dict[str, Any]:
    """
    Sign in on this machine: show a code to approve in a browser, then create a
    Camoucat Pro key for this machine and store it. Returns the token response's
    account and user, and where the key was stored. The key is `build`'s API's.
    """
    base = api_base(build)
    start = post("/api/v1/device/start", {"client": client_name()}, base=base)
    echo(f"Open {start['verification_uri_complete']}")
    echo(f"and confirm the code {start['user_code']}.")
    interval = float(start["interval"])
    deadline = time.monotonic() + float(start["expires_in"])
    while True:
        sleep(interval)
        if time.monotonic() > deadline:
            raise NotSignedIn("The sign-in code expired before it was approved. Run `camoucat login` again.")
        try:
            granted = post("/api/v1/device/token", {"device_code": start["device_code"]}, base=base)
            break
        except ProError as error:
            if error.code == "authorization_pending" or isinstance(error, ProUnavailable):
                continue
            if error.code == "slow_down":
                interval += 5
                continue
            if error.code in ("expired_token", "access_denied", "invalid_grant"):
                raise NotSignedIn(f"Sign-in did not complete: {error.message} Run `camoucat login` again.") from None
            raise
    # The device flow grants a management token, which cannot run a browser; a
    # runtime key is what a lease is minted with, so one is created for this machine.
    created = post(
        "/api/v1/keys",
        {"name": f"camoucat on {socket.gethostname()}"[:64]},
        key=granted["access_token"],
        base=base,
    )
    return {"account": granted["account"], "user": granted["user"], "path": store_key(created["api_key"])}


# What a host profile's notices mean for the page: its hardware is not the machine's it was made on, or
# nobody can tell. Each is a LeakWarning; the rest of a lease's notices are only logged.
HOST_NOTICE_LEAKS = ("machine_mismatch", "machine_unknown", "observed_mismatch")
OBSERVED_TIMEOUT_S = 10.0
# SPEC-PROFILES § 13.5: strings are at most this long.
OBSERVED_STRING_MAX = 256

# Read in one page of a host profile's browser right after it starts: what the page sees of the machine.
READ_OBSERVED = """() => {
    let webgl = null;
    try {
        const gl = document.createElement('canvas').getContext('webgl');
        if (gl) {
            const info = gl.getExtension('WEBGL_debug_renderer_info');
            webgl = {
                vendor: String(gl.getParameter(info ? info.UNMASKED_VENDOR_WEBGL : gl.VENDOR)),
                renderer: String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)),
            };
        }
    } catch (e) {}
    return {
        webgl,
        screen: { width: screen.width, height: screen.height, device_pixel_ratio: window.devicePixelRatio },
        hardware_concurrency: navigator.hardwareConcurrency,
        device_memory: navigator.deviceMemory === undefined ? null : navigator.deviceMemory,
        platform: navigator.platform,
    };
}"""


def observed_body(read: Dict[str, Any]) -> Dict[str, Any]:
    """READ_OBSERVED's answer as the PUT /observed body: strings cut to the limit, numbers positive."""

    def text(value: Any) -> str:
        return str(value)[:OBSERVED_STRING_MAX]

    def positive(value: Any, floor: float = 1) -> Any:
        return value if isinstance(value, (int, float)) and value > 0 else floor

    webgl = read.get("webgl")
    screen = read.get("screen") or {}
    memory = read.get("device_memory")
    return {
        "webgl": {"vendor": text(webgl.get("vendor")), "renderer": text(webgl.get("renderer"))}
        if isinstance(webgl, dict)
        else None,
        "screen": {
            "width": int(positive(screen.get("width"))),
            "height": int(positive(screen.get("height"))),
            "device_pixel_ratio": positive(screen.get("device_pixel_ratio")),
        },
        "hardware_concurrency": int(positive(read.get("hardware_concurrency"))),
        "device_memory": memory if isinstance(memory, (int, float)) and memory > 0 else None,
        "platform": text(read.get("platform") or ""),
    }


def observe(lease: Optional[Lease], context: Any) -> None:
    """
    For a host profile's lease: read what a page of `context` (its persistent
    context, just launched) sees of this machine, and report it in the
    background. Logged, never raised.
    """
    if lease is None or not getattr(lease, "host_profile", False) or lease.observing:
        return
    try:
        page = context.new_page()
        try:
            read = page.evaluate(READ_OBSERVED)
        finally:
            page.close()
    except Exception as error:  # nosec
        log.warning("camoucat-pro: could not read what this host profile's browser presents: %s", error)
        return
    lease.report_in_background(read)


async def observe_async(lease: Optional[Lease], context: Any) -> None:
    """observe() for an async persistent context."""
    if lease is None or not getattr(lease, "host_profile", False) or lease.observing:
        return
    try:
        page = await context.new_page()
        try:
            read = await page.evaluate(READ_OBSERVED)
        finally:
            await page.close()
    except Exception as error:  # nosec
        log.warning("camoucat-pro: could not read what this host profile's browser presents: %s", error)
        return
    lease.report_in_background(read)


def warn_host_notices(notices: Any) -> None:
    """A LeakWarning for each notice that says a host profile does not present the machine it was made on."""
    from ._warnings import LeakWarning

    for notice in notices or ():
        if isinstance(notice, dict) and notice.get("code") in HOST_NOTICE_LEAKS and notice.get("message"):
            LeakWarning.warn(f"Camoucat Pro: {notice['message']} ({notice['code']})")


# ── camoucat pro --activate ──────────────────────────────────────────────────

# What --activate shows of a granted section: never its credentials. The lease's `egress` section is
# what the `managed` launch option asked for, so it is shown under that name.
_SHOWN = {"egress": ("class", "country"), "gpu": ("mode", "renderer"), "captcha": ("remaining",)}
_LABEL = {"egress": "managed"}


def _granted(name: str, section: Dict[str, Any]) -> str:
    detail = ", ".join(str(section[field]) for field in _SHOWN.get(name, ()) if section.get(field) is not None)
    label = _LABEL.get(name, name)
    return f"{label}: granted ({detail})" if detail else f"{label}: granted"


def activate(build_file: str, target_os: str, key: Optional[str] = None, echo: Callable[[str], None] = print) -> bool:
    """
    `camoucat pro --activate`: mint a lease for the Pro build whose pro-build.json
    is `build_file`, for an identity of `target_os` ('win', 'mac', 'lin'), report
    what the lease grants, and release it. Returns whether the API granted it.
    """
    try:
        build = read_build(build_file)
        if build is None:
            echo(f"[FAIL] no Camoucat Pro build: {build_file} does not exist")
            return False
        lease = acquire(build, target_os, key)
    except (ProError, PermissionError, ValueError) as error:
        echo(f"[FAIL] lease: {error}")
        return False
    try:
        echo(
            f"[ ok ] lease verified: {lease.lease_id} for {build.version}, "
            f"{lease.target_os} identity, {lease._fidelity} fidelity"
        )
        for name in SECTIONS:
            section = lease.grants.get(name)
            echo(f"[ ok ] {_granted(name, section)}" if section else f"[ -- ] {_LABEL.get(name, name)}: not granted")
    finally:
        released = lease.release()
    echo("[ ok ] lease released" if released else "[ -- ] lease not released: the API frees it when it expires")
    return True
