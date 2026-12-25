"""
Camoucat Pro: signing in, and the session lease a Pro build starts with.

A Pro build ships pro-build.json beside its executable. The browser verifies a
signed lease from the file named by CAMOU_LEASE_FILE and will not start without
one. This module is the client half: it mints the lease from the Camoucat Pro
API, writes the file, renews it while the browser runs, and releases it when
the browser closes. A build without pro-build.json is launched as before, with
no request made. See docs/pro.md.
"""

import asyncio
import atexit
import base64
import getpass
import hashlib
import json
import logging
import os
import random
import re
import shutil
import socket
import subprocess  # nosec
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional
from urllib.parse import urlencode, urlsplit

import requests
from platformdirs import user_config_dir

from .gpudisplay import GpuDisplay
from .product import PRODUCT
from .exceptions import (
    AccountSuspended,
    BuildNotAllowlisted,
    CapabilityMismatch,
    EgressUnavailable,
    GpuLimitReached,
    GpuUnavailable,
    InvalidRequest,
    LeaseLimitReached,
    LeaseRefused,
    NotSignedIn,
    PlanRequired,
    ProClockSkew,
    ProError,
    ProfileMismatch,
    ProNotLaunched,
    ProUnavailable,
    RateLimited,
    StatePoolSealed,
    TargetUnavailable,
    TopupRequired,
    WalletEmpty,
)

# The launcher's environment variables: CAMOUCAT_PRO_API, and when that is not
# set the old name's CAMOUFOX_PRO_API (_env, Product.getenv).
API_ENV = PRODUCT.env_var("PRO_API")
KEY_ENV = PRODUCT.env_var("PRO_KEY")
# The browser reads these two, under these names, whatever the launcher is called.
LEASE_FILE_ENV = "CAMOU_LEASE_FILE"
# Where a Pro build reads its remote-rendering lease from, when the lease grants one.
RENDER_FILE_ENV = "RENDERFARM_FIREFOX_CONFIG"
# Set by a launch with farm_gpu=False: the Pro build then draws WebGL, WebGPU and
# canvas on this machine's GPU, and does not refuse to start for drawing an
# identity whose GPU is not the farm's.
RENDER_LOCAL_PREF = "camoufox.pro.render_local"
DEFAULT_API = "https://api.camoubrowser.com"
# The same API under its name before 2026-12-20, which it still answers to: a Pro
# build from before then names it in its pro-build.json.
FORMER_APIS = ("https://api.camoufox.com",)
KEY_PREFIX = "cfp_live_"

# SPEC-LEASE § 10: mint retries, the heartbeat backoff table, and the skew
# thresholds (the last is the lease grace, past which a fresh token already
# looks expired to the browser).
MINT_RETRY_S = (1, 2, 4)
# A profile another session holds: how long a mint waits for it (its commit
# releases the lease), polling at most this often. CAMOUCAT_PRO_PROFILE_WAIT
# overrides the wait, in seconds; 0 refuses at once.
PROFILE_WAIT_S = 120.0
PROFILE_POLL_S = 5.0
PROFILE_WAIT_ENV = PRODUCT.env_var("PRO_PROFILE_WAIT")
HEARTBEAT_BACKOFF_S = (5, 10, 20, 40, 60)
HEARTBEAT_TIMEOUT_S = 10
RELEASE_TIMEOUT_S = 5
UNREACHABLE_WARN_S = 180
SKEW_WARN_S = 60
SKEW_REFUSE_S = 180
STALE_LEASE_S = 24 * 3600

REFUSAL = re.compile(r"camoufox-pro: lease refused \(([^)\n]*)\)")
NOT_SIGNED_IN = f"{PRODUCT.title} Pro needs a key: run `{PRODUCT.name} login`, or set {KEY_ENV}."

HOST_OS = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
TARGET_OS = {"win": "windows", "mac": "macos", "lin": "linux"}
OS_CODE = {name: code for code, name in TARGET_OS.items()}
_OS_TITLE = {"win": "Windows", "mac": "macOS", "lin": "Linux"}
# The sections a lease answer carries, each null when the lease does not grant it.
SECTIONS = ("profile", "egress", "gpu", "captcha")

log = logging.getLogger("camoucat.pro")

_BY_CODE = {
    "invalid_request": InvalidRequest,
    "invalid_api_key": NotSignedIn,
    "wallet_empty": WalletEmpty,
    "plan_required": PlanRequired,
    "topup_required": TopupRequired,
    "account_suspended": AccountSuspended,
    "build_not_allowlisted": BuildNotAllowlisted,
    "lease_limit_reached": LeaseLimitReached,
    "capability_mismatch": CapabilityMismatch,
    "rate_limited": RateLimited,
    "profile_mismatch": ProfileMismatch,
    "state_pool_sealed": StatePoolSealed,
    "gpu_unavailable": GpuUnavailable,
    "gpu_limit_reached": GpuLimitReached,
    "egress_unavailable": EgressUnavailable,
    "target_unavailable": TargetUnavailable,
}


def _env(variable: str) -> str:
    """The launcher's environment variable `variable`, or an old name's (Product.getenv)."""
    return (PRODUCT.getenv(variable.removeprefix(f"{PRODUCT.name.upper()}_")) or "").strip()


def api_base(build: Optional["ProBuild"] = None) -> str:
    """The API to call: CAMOUCAT_PRO_API, else the one the build was made for, else the default."""
    return (_env(API_ENV) or (build.api if build else None) or DEFAULT_API).rstrip("/")


def client_name() -> str:
    """What this launcher signs in and mints leases as: camoucat-python/<driver version>."""
    return f"{PRODUCT.name}-python/{package_version('camoucore')}"


# ── files only this user may read ────────────────────────────────────────────


def _owner_only(path: Path) -> None:
    """Windows has no mode bits; strip inherited ACEs and grant the owner alone."""
    subprocess.run(  # nosec
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{getpass.getuser()}:F"],
        check=True,
        capture_output=True,
    )


def _private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        _owner_only(path)
    else:
        path.chmod(0o700)


def write_private(path: Path, data: bytes, *, replace: bool = True) -> bool:
    """
    Replace `path` atomically with a file only this user can read: a temporary
    file beside it, fsynced, then renamed over it, so a reader never sees half a
    file (SPEC-LEASE § 8.3). With `replace=False` an existing file is kept and
    False is returned.
    """
    _private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=f"{path.name}.tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "nt":
            _owner_only(Path(tmp))
        if replace:
            os.replace(tmp, path)
            return True
        # A link fails rather than replace a file another process wrote first.
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        finally:
            Path(tmp).unlink(missing_ok=True)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ── the key ──────────────────────────────────────────────────────────────────


CREDENTIALS = "pro-credentials.json"


def credential_path() -> Path:
    """Where `camoucat login` stores the key: the launcher's config folder."""
    return PRODUCT.config_dir / CREDENTIALS


def _stored_path() -> Optional[Path]:
    """The stored key's file: the launcher's own, else one a sign-in under an
    old name (Product.aliases) left, so a rename does not sign anyone out."""
    for name in PRODUCT.names:
        path = Path(user_config_dir(name)) / CREDENTIALS
        if path.exists():
            return path
    return None


def _stored_key() -> Optional[str]:
    path = _stored_path()
    if path is None:
        return None
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise PermissionError(
            f"{path} can be read by other users, so it is not used. Run: chmod 600 {path}"
        )
    return json.loads(path.read_text())["api_key"]


def stored_key() -> Optional[str]:
    """The key `camoucat login` stored, or None."""
    return _stored_key()


def resolve_key(explicit: Optional[str] = None) -> str:
    """The key to use: the `pro_key` argument, else CAMOUCAT_PRO_KEY, else `camoucat login`'s."""
    key = explicit or _env(KEY_ENV) or _stored_key()
    if not key:
        raise NotSignedIn(NOT_SIGNED_IN)
    if not key.startswith(KEY_PREFIX):
        raise NotSignedIn(f"A {PRODUCT.title} Pro key starts with {KEY_PREFIX}. {NOT_SIGNED_IN}")
    return key


# ── before Pro opens ─────────────────────────────────────────────────────────

# What anyone without a key is told when they ask for a Pro feature. Pro is run
# for people who hold a key; for everyone else every Pro option, a Pro build and
# the Pro commands stop here, before anything is downloaded or asked of an API.
WAITLIST = "We will be launching soon! Please join the waitlist here: camoubrowser.com"


def has_key(explicit: Optional[str] = None) -> bool:
    """Whether a key is at hand: `pro_key`, CAMOUCAT_PRO_KEY, or the one `camoucat login` stored.
    Only looked at; whether the API takes it is the API's to say."""
    return bool(explicit or _env(KEY_ENV) or _stored_key())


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


def masked(key: str) -> str:
    return f"{KEY_PREFIX}...{key[-4:]}"


def store_key(key: str) -> Path:
    path = credential_path()
    write_private(path, json.dumps({"api_key": key}).encode())
    return path


def forget_key() -> Optional[str]:
    """Delete the stored key. Returns its masked form, or None when there was none."""
    path = _stored_path()
    if path is None:
        return None
    key = json.loads(path.read_text())["api_key"]
    path.unlink()
    return masked(key)


# ── the API ──────────────────────────────────────────────────────────────────


def _error(status: int, body: Dict[str, Any], retry_after: Optional[str]) -> ProError:
    code = body.get("error")
    message = str(body.get("message") or f"HTTP {status}")
    if code == "invalid_api_key":
        message = f"{message} {NOT_SIGNED_IN}"
    if code == "lease_limit_reached":
        holders = body.get("details", {}).get("holders", [])
        held = ", ".join(
            f"{holder.get('host_label') or holder.get('host_fingerprint', '')[:12]} until {holder.get('expires_at')}"
            for holder in holders
        )
        message = f"{message} Held by: {held}." if held else message
    kind = _BY_CODE.get(code) or (
        RateLimited if status == 429 else ProUnavailable if status >= 500 else ProError
    )
    wait = body.get("retry_after") or retry_after
    return kind(
        message,
        code=code,
        status=status,
        resolution_url=body.get("resolution_url"),
        retry_after=int(wait) if wait is not None else None,
        details=body.get("details"),
    )


def call(
    method: str,
    route: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    key: Optional[str] = None,
    timeout: float = 30,
    base: Optional[str] = None,
) -> Dict[str, Any]:
    """Call the Camoucat Pro API. Every failure is a ProError; ProUnavailable is the retryable kind."""
    base = base or api_base()
    headers = {"User-Agent": client_name()}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        response = requests.request(method, f"{base}{route}", json=payload, headers=headers, timeout=timeout)
    except requests.RequestException as error:
        raise ProUnavailable(f"The Camoucat Pro API at {base} could not be reached: {error}") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400:
        raise _error(response.status_code, body if isinstance(body, dict) else {}, response.headers.get("Retry-After"))
    return body


def post(
    route: str, payload: Dict[str, Any], *, key: Optional[str] = None, timeout: float = 30, base: Optional[str] = None
) -> Dict[str, Any]:
    return call("POST", route, payload, key=key, timeout=timeout, base=base)


def _transient(error: ProError) -> bool:
    return isinstance(error, (ProUnavailable, RateLimited))


def profile_wait_s() -> float:
    raw = _env(PROFILE_WAIT_ENV)
    if not raw:
        return PROFILE_WAIT_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        raise ValueError(f"{PROFILE_WAIT_ENV} must be a number of seconds, not {raw!r}") from None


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


# ── the lease ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ProBuild:
    """What a Pro build's pro-build.json declares."""

    build_hash: str
    version: str
    target: str
    # The Pro API whose signing keys the build trusts; None for the default.
    api: Optional[str] = None


def read_build(path: str) -> Optional[ProBuild]:
    """The build's pro-build.json, or None when the build is not a Pro build."""
    try:
        with open(path, "rb") as handle:
            declared = json.loads(handle.read())
    except FileNotFoundError:
        return None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(declared.get("build_hash"))):
        raise ValueError(f"{path} does not declare a build_hash of the form sha256:<64 hex>.")
    api = declared.get("api")
    if api is not None:
        parts = urlsplit(str(api))
        if parts.scheme != "https" or not parts.hostname or parts.path.strip("/") or parts.query:
            raise ValueError(f"{path} declares api {api!r}, which is not an https origin.")
    return ProBuild(declared["build_hash"], str(declared.get("version")), str(declared.get("target")), api)


def lease_dir() -> Path:
    """SPEC-LEASE § 8.1."""
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "camoucat-pro" / "leases"
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return Path(runtime) / "camoucat-pro" if runtime else Path.home() / ".cache" / "camoucat-pro" / "leases"


def host_fingerprint_of(host_id: str, os_name: str, username: str) -> str:
    """SPEC-LEASE § 10.6. Telemetry naming this install; the API never refuses on it."""
    return hashlib.sha256(f"cfp-host-v1\0{host_id}\0{os_name}\0{username}".encode()).hexdigest()


def host_fingerprint() -> str:
    path = PRODUCT.cache_dir / "pro" / "host.id"
    try:
        host_id = path.read_text().strip()
    except FileNotFoundError:
        host_id = os.urandom(16).hex()
        write_private(path, host_id.encode())
    return host_fingerprint_of(host_id, HOST_OS, getpass.getuser())


def token_fields(token: str) -> Dict[str, Any]:
    """The binding fields, read back from the token (SPEC-LEASE § 5.2) so the file always matches it."""
    body = token[len("cfl1_"):]
    raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    profile = raw[26:42]
    return {
        "lease_id": str(uuid.UUID(bytes=raw[2:18])),
        "account_id": int.from_bytes(raw[18:26], "big"),
        "profile_id": None if profile == bytes(16) else str(uuid.UUID(bytes=profile)),
        "build_hash": raw[42:74].hex(),
        "issued_at": int.from_bytes(raw[74:82], "big"),
        "expires_at": int.from_bytes(raw[82:90], "big"),
    }


def lease_file_bytes(token: str, target_os: str, fidelity: str, written_at: int) -> bytes:
    """SPEC-LEASE § 8.2. Byte for byte what the TypeScript launcher writes for the same inputs."""
    body = {
        "v": 1,
        **token_fields(token),
        "token": token,
        "os": target_os,
        "fidelity": fidelity,
        "paths": {"identity_bundle": None, "font_metrics": None, "scene_cache_dir": None, "gpu_bundle": None},
        "written_at": written_at,
    }
    return json.dumps(body, separators=(",", ":")).encode()


_skew_warned = False


def _check_skew(server_time: str) -> float:
    global _skew_warned
    skew = datetime.fromisoformat(server_time.replace("Z", "+00:00")).timestamp() - time.time()
    if abs(skew) > SKEW_WARN_S and not _skew_warned:
        _skew_warned = True
        log.warning(
            "camoucat-pro: this machine's clock is %+.0f s off the API's; lease expiry is "
            "evaluated on this machine's clock; fix NTP",
            skew,
        )
    return skew


def clean_stale_leases() -> None:
    """Remove lease files a process that died without releasing left behind (SPEC-LEASE § 8.1)."""
    directory = lease_dir()
    if not directory.is_dir():
        return
    cutoff = time.time() - STALE_LEASE_S
    for path in directory.iterdir():
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except FileNotFoundError:
            continue


@dataclass(frozen=True)
class ProSession:
    """What a Pro browser or persistent context exposes of its lease, as `.pro`."""

    lease_id: str
    # The captcha solver the lease grants: `endpoint` is the base URL of a
    # CaptchaKraken solve API, for the CaptchaKraken client with your Camoucat
    # Pro key (docs/pro.md). None when the lease does not grant it.
    captcha: Optional[Dict[str, Any]]


class Lease:
    """
    One browser's lease: minted on creation, renewed in a daemon thread, and
    released by `release()`, which is idempotent and safe from any thread.

    `request` is what the mint asks for beyond the build and OS, each field left
    out unless set: `profile` names the profile to launch (and `warm_plan` the
    plan a new one is created with), `managed: False` asks for no managed proxy
    (the caller's own proxy is never replaced), `True` or a dict asks for one
    (camoucat.managed.managed_request builds it), and `gpu: False` renders on
    this machine.
    """

    def __init__(
        self,
        build: ProBuild,
        target_os: str,
        key: str,
        request: Optional[Dict[str, Any]] = None,
        machine: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.build = build
        self.target_os = target_os
        self.request = dict(request or {})
        # This machine's class (host_machine.machine_class), sent with every mint.
        self.machine = machine
        # Whether this lease has reported what its browser observed (a host profile's, once).
        self.observed_reported = False
        self._observed_thread: Optional[threading.Thread] = None
        self._key = key
        self._base = api_base(build)
        self._host = host_fingerprint()
        self.path: Optional[Path] = None
        self.lease_id: Optional[str] = None
        self.grants: Dict[str, Any] = {}
        # The account the lease belongs to.
        self.account_id = 0
        # The remote-rendering file, while the lease grants remote rendering.
        self.render_path: Optional[Path] = None
        # Run in place of a plain release when the browser closes.
        self.on_close: Optional[Callable[["Lease"], None]] = None
        # Run when the process exits with the browser never closed, before the release.
        self.on_abort: Optional[Callable[["Lease"], None]] = None
        # Sent with each heartbeat once set: whether the profile has state not yet committed.
        self.state_dirty: Optional[bool] = None
        # Directories and files that go with the lease: deleted when it ends.
        self.scratch: List[Path] = []
        self._close_lock = threading.Lock()
        self._closed = False
        self._close_error: Optional[BaseException] = None
        self.claimed = False
        self._seq = 0
        self._heartbeat_s = 60.0
        self._fidelity = "native"
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._release_lock = threading.Lock()
        self._released = False
        self._mint()
        _LIVE[str(self.path)] = self
        self._thread = threading.Thread(target=self._beat, name="camoucat-pro-heartbeat", daemon=True)
        self._thread.start()

    def api(self, method: str, route: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Call the API with this lease's key."""
        return call(method, route, payload, key=self._key, base=self._base)

    def send(
        self,
        method: str,
        route: str,
        params: Dict[str, str],
        *,
        data: Any = None,
        content_type: Optional[str] = None,
        stream: bool = False,
        timeout: float = 600,
    ) -> requests.Response:
        """
        An API call whose body or answer is not JSON (a profile's served state),
        with this lease's key. Refusals raise as `call` raises them.
        """
        headers = {"User-Agent": client_name(), "Authorization": f"Bearer {self._key}"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            response = requests.request(
                method, f"{self._base}{route}", params=params, data=data, headers=headers, stream=stream, timeout=timeout
            )
        except requests.RequestException as error:
            raise ProUnavailable(f"The Camoucat Pro API at {self._base} could not be reached: {error}") from None
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            raise _error(response.status_code, body if isinstance(body, dict) else {}, response.headers.get("Retry-After"))
        return response

    def _mint(self) -> None:
        body = {
            **self.request,
            "build_hash": self.build.build_hash,
            "os": self.target_os,
            "client": client_name(),
            "host": {
                "fingerprint": self._host,
                "label": socket.gethostname()[:64],
                "capability": {"host": {"os": HOST_OS, **({"machine": self.machine} if self.machine else {})}},
            },
            # One key across the retries of this mint, so a retry after a lost
            # response gets the same lease back rather than a second one.
            "idempotency_key": uuid.uuid4().hex,
        }
        retries = iter(MINT_RETRY_S)
        waited, patience = 0.0, profile_wait_s()
        while True:
            try:
                lease = post("/api/v1/leases", body, key=self._key, base=self._base)
                break
            except ProError as error:
                if error.code == "lease_conflict":
                    # Another session holds the profile, most often the last one
                    # still committing its state: its commit releases the lease.
                    pause = min(float(error.retry_after or PROFILE_POLL_S), PROFILE_POLL_S)
                    if waited + pause > patience:
                        raise
                    if not waited:
                        log.info("camoucat-pro: the profile is held by another session; waiting up to %.0f s", patience)
                    time.sleep(pause)
                    waited += pause
                    continue
                delay = next(retries, None)
                if delay is None or not _transient(error):
                    raise
                time.sleep(error.retry_after or delay)
        if self.lease_id and self.grants.get("egress"):
            log.warning(
                "camoucat-pro: the new lease carries a new managed proxy credential; the running browser "
                "keeps the old one, so restart it to use the managed proxy again"
            )
        self.lease_id = lease["lease_id"]
        self.grants = {name: lease.get(name) for name in SECTIONS}
        from .proxy_session import log_notices
        log_notices(lease.get("notices"))
        warn_host_notices(lease.get("notices"))
        self.account_id = int(lease.get("account_id") or token_fields(lease["token"])["account_id"])
        self._seq = 0
        self._heartbeat_s = float(lease["limits"]["heartbeat_s"])
        self._fidelity = lease["host"]["fidelity"]
        if self.path is None:
            self.path = lease_dir() / f"{token_fields(lease['token'])['lease_id']}.json"
        skew = _check_skew(lease["server_time"])
        if abs(skew) > SKEW_REFUSE_S:
            self._post_release("error")
            raise ProClockSkew(skew)
        self._write(lease["token"])
        self._write_render(self.grants.get("gpu"))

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
            answer = call(
                "PUT", f"/api/v1/leases/{self.lease_id}/observed", observed_body(observed),
                key=self._key, timeout=OBSERVED_TIMEOUT_S, base=self._base,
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
        from .proxy_session import log_notices

        log_notices(answer.get("notices"))
        warn_host_notices(answer.get("notices"))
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

    def _write(self, token: str) -> None:
        with self._write_lock:
            if self._released:
                return
            write_private(self.path, lease_file_bytes(token, self.target_os, self._fidelity, int(time.time())))

    def _write_render(self, gpu: Optional[Dict[str, Any]]) -> None:
        """Write the remote-rendering file verbatim, as the browser reads it, when `gpu` carries one."""
        if not gpu or not gpu.get("render"):
            return
        with self._write_lock:
            if self._released:
                return
            if self.render_path is None:
                self.render_path = self.path.with_name(self.path.stem + ".render.json")
            write_private(self.render_path, json.dumps(gpu["render"], separators=(",", ":")).encode())

    def _next_beat(self) -> float:
        # Jittered by a twelfth, so a fleet started together does not beat together.
        return self._heartbeat_s * random.uniform(11 / 12, 13 / 12)  # nosec

    def _beat(self) -> None:
        """SPEC-LEASE § 10.2 and § 10.3."""
        wait = self._next_beat()
        failing_since: Optional[float] = None
        failures = 0
        while not self._stop.wait(wait):
            try:
                answer = post(
                    f"/api/v1/leases/{self.lease_id}/heartbeat",
                    {
                        "seq": self._seq + 1,
                        "host": {"fingerprint": self._host},
                        **({} if self.state_dirty is None else {"state_dirty": self.state_dirty}),
                    },
                    key=self._key,
                    timeout=HEARTBEAT_TIMEOUT_S,
                    base=self._base,
                )
            except ProError as error:
                if self._stop.is_set():
                    return
                # A 402 cannot happen on a heartbeat (allowances are checked at
                # mint), so it is treated as the server failing.
                if _transient(error) or error.status == 402:
                    if failing_since is None:
                        failing_since = time.monotonic()
                    elif time.monotonic() - failing_since >= UNREACHABLE_WARN_S:
                        log.warning(
                            "camoucat-pro: the API has been unreachable for %.0f s; the browser keeps "
                            "running until its lease expires",
                            time.monotonic() - failing_since,
                        )
                        failing_since = float("inf")  # warned; not again this outage
                    wait = error.retry_after or HEARTBEAT_BACKOFF_S[min(failures, len(HEARTBEAT_BACKOFF_S) - 1)]
                    failures += 1
                    continue
                if error.code == "lease_not_found" and not self._stop.is_set():
                    # Swept after an outage, or released elsewhere: one new lease into the same file.
                    try:
                        self._mint()
                    except ProError as again:
                        log.error("camoucat-pro: lease %s is gone and a new one was refused: %s", self.lease_id, again)
                        return
                    failing_since, failures, wait = None, 0, self._next_beat()
                    continue
                log.error("camoucat-pro: heartbeat refused, the lease will not be renewed: %s", error)
                return
            self._seq += 1
            _check_skew(answer["server_time"])
            self._write(answer["token"])
            self._write_render(answer.get("gpu"))
            if answer.get("gpu") is None and self.grants.get("gpu"):
                if any(notice.get("code") == "gpu_lost" for notice in answer.get("notices") or ()):
                    log.warning(
                        "camoucat-pro: remote rendering for this browser was lost; restart it with a new "
                        "lease to render remotely again"
                    )
            failing_since, failures, wait = None, 0, self._next_beat()

    def _post_release(self, reason: str) -> bool:
        for attempt in range(2):
            try:
                post(f"/api/v1/leases/{self.lease_id}/release", {"reason": reason}, key=self._key, timeout=RELEASE_TIMEOUT_S, base=self._base)
                return True
            except ProError as error:
                if attempt or not _transient(error):
                    log.warning("camoucat-pro: releasing lease %s failed: %s", self.lease_id, error)
                    return False
        return False

    def release(self, reason: str = "clean_exit") -> bool:
        """
        Release the lease and delete its file. Only the first call does anything.
        Returns whether this call's release reached the API.
        """
        return self._end(lambda: self._post_release(reason))

    def stop_renewing(self) -> None:
        """Stop renewing, for a lease about to end with a commit that releases it."""
        self._stop.set()

    def forget(self) -> bool:
        """Stop renewing and delete the files of a lease the API already released (a commit with release)."""
        return self._end(lambda: True)

    def _end(self, released: Callable[[], bool]) -> bool:
        with self._release_lock:
            if self._released:
                return False
            self._stop.set()
            with self._write_lock:
                self._released = True
            _LIVE.pop(str(self.path), None)
            done = released()
            for path in (self.path, self.render_path):
                if path is not None:
                    path.unlink(missing_ok=True)
            for path in self.scratch:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            return done

    def close(self) -> None:
        """
        End the browser session: `on_close` when one is set (a profile's state
        sync, which releases the lease itself), else a release. Only the first
        call does anything; every call raises what it raised.
        """
        # A report still in flight goes first: the lease it names ends below.
        reporting = self._observed_thread
        if reporting is not None and reporting is not threading.current_thread():
            reporting.join(OBSERVED_TIMEOUT_S)
        with self._close_lock:
            if not self._closed:
                self._closed = True
                try:
                    if self.on_close is not None:
                        self.on_close(self)
                    else:
                        self.release()
                except BaseException as error:
                    self._close_error = error
        if self._close_error is not None:
            raise self._close_error


_LIVE: Dict[str, Lease] = {}


def _release_all() -> None:
    for lease in list(_LIVE.values()):
        if lease.on_abort is not None:
            try:
                lease.on_abort(lease)
            except Exception as error:  # an exit hook must not stop the others' releases
                log.warning("camoucat-pro: keeping lease %s's state for the next launch failed: %s", lease.lease_id, error)
        lease.release("driver_shutdown")


atexit.register(_release_all)


def served_gpus(build: ProBuild, target_os: str, key: Optional[str] = None) -> FrozenSet[str]:
    """The WebGL renderers the Pro render farm draws on for this build's `target_os` ('win', 'mac', 'lin')
    identities: the only GPUs such an identity may claim. Empty when the farm draws none for that OS."""
    query = urlencode({"build_hash": build.build_hash, "os": TARGET_OS[target_os]})
    return frozenset(call("GET", f"/api/v1/gpus?{query}", key=resolve_key(key), base=api_base(build))["renderers"])


def acquire(
    build: ProBuild,
    target_os: str,
    key: Optional[str] = None,
    request: Optional[Dict[str, Any]] = None,
    machine: Optional[Dict[str, Any]] = None,
) -> Lease:
    """
    Mint a lease for a Pro build about to launch an identity of `target_os` ('win', 'mac', 'lin'),
    on this machine of class `machine` (host_machine.machine_class), when known.
    """
    resolved = resolve_key(key)
    clean_stale_leases()
    return Lease(build, TARGET_OS[target_os], resolved, request, machine)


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


def claim(options: Dict[str, Any], display: Any = None) -> Optional[Any]:
    """
    The lease or managed proxy session opened for these options,
    taken by the browser about to launch with them on `display`. None for a stock
    build with no session.
    """
    lease = _LIVE.get(str(options.get("env", {}).get(LEASE_FILE_ENV)))
    if lease is None:
        from .proxy_session import claim as claim_proxy
        return claim_proxy(options)
    if lease.claimed:
        raise ValueError(
            "These launch options' Camoucat Pro lease is already held by another browser. "
            "Each browser needs its own: call launch_options() once per browser."
        )
    lease.claimed = True
    # The farm draws a farm lease's frames, so a local GPU display would only contradict them.
    if lease.grants.get("gpu") and isinstance(display, GpuDisplay):
        lease.release("error")
        raise ValueError(
            "headless='virtual-gpu' renders on this machine's GPU, and this Camoucat Pro lease renders on a "
            "remote GPU. Pass farm_gpu=False to render locally, or headless='virtual' to let the remote GPU draw."
        )
    return lease


def refusal(error: BaseException) -> Optional[str]:
    """The reason in a Pro browser's `lease refused` line, when a launch failed with one."""
    match = REFUSAL.search(str(error))
    return match.group(1) if match else None


def launch_failed(lease: Optional[Lease], error: BaseException) -> None:
    """
    For a launch that raised `error`: release its lease, and raise LeaseRefused
    when the browser exited because it refused the lease.
    """
    if lease:
        lease.release("error")
    reason = refusal(error)
    if reason is not None:
        raise LeaseRefused(reason) from error


def _close_quietly(lease: Lease) -> None:
    # A failed sync has already said why; close() still raises it.
    try:
        lease.close()
    except Exception:  # nosec
        pass


def attach_lease(lease: Lease, target: Any, event: str, *, is_async: bool = False) -> Any:
    """
    End `lease`'s session when the browser or persistent context emits `event`,
    make `close()` return only once that is done (a profile's state is synced by
    then), and expose the session as `target.pro`.
    """

    def closed(*_: Any) -> None:
        # Off the caller's thread, so an async event loop is never blocked by the
        # request; not a daemon, so the interpreter finishes it before exiting.
        try:
            threading.Thread(target=_close_quietly, args=(lease,), name="camoucat-pro-close").start()
        except RuntimeError:
            _close_quietly(lease)

    target.on(event, closed)
    original = target.close
    if is_async:

        async def close_async(*args: Any, **kwargs: Any) -> None:
            await original(*args, **kwargs)
            await asyncio.get_running_loop().run_in_executor(None, lease.close)

        target.close = close_async
    else:

        def close(*args: Any, **kwargs: Any) -> None:
            original(*args, **kwargs)
            lease.close()

        target.close = close
    target.pro = ProSession(lease_id=str(lease.lease_id), captcha=lease.grants.get("captcha"))
    return target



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
