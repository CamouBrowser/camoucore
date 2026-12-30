"""
The session lease a launcher's Pro build starts with.

A Pro build ships pro-build.json beside its executable. The browser verifies a
signed lease from the file named by CAMOU_LEASE_FILE and will not start without
one. This module is the client half: it mints the lease from the Pro API, writes
the file, renews it while the browser runs, and releases it when the browser
closes. A launcher binds it to its Product (`Pro`) in its `pro` module, which
also holds what only its own builds have.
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
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Type
from urllib.parse import urlencode, urlsplit

import requests
from platformdirs import user_config_dir

from ..exceptions import (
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
    ProUnavailable,
    RateLimited,
    StatePoolSealed,
    TargetUnavailable,
    TopupRequired,
    WalletEmpty,
)
from ..product import Product

# The browser reads the lease from the file this names, whatever the launcher is called.
LEASE_FILE_ENV = "CAMOU_LEASE_FILE"
DEFAULT_API = "https://api.camoubrowser.com"
KEY_PREFIX = "cfp_live_"
CREDENTIALS = "pro-credentials.json"

# SPEC-LEASE § 10: mint retries, the heartbeat backoff table, and the skew
# thresholds (the last is the lease grace, past which a fresh token already
# looks expired to the browser).
MINT_RETRY_S = (1, 2, 4)
# A profile another session holds: how long a mint waits for it (its commit
# releases the lease), polling at most this often. <LAUNCHER>_PRO_PROFILE_WAIT
# overrides the wait, in seconds; 0 refuses at once.
PROFILE_WAIT_S = 120.0
PROFILE_POLL_S = 5.0
HEARTBEAT_BACKOFF_S = (5, 10, 20, 40, 60)
HEARTBEAT_TIMEOUT_S = 10
RELEASE_TIMEOUT_S = 5
UNREACHABLE_WARN_S = 180
SKEW_WARN_S = 60
SKEW_REFUSE_S = 180
STALE_LEASE_S = 24 * 3600

# Every Pro browser prints this line, under the first one's old name.
REFUSAL = re.compile(r"camoufox-pro: lease refused \(([^)\n]*)\)")

HOST_OS = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
TARGET_OS = {"win": "windows", "mac": "macos", "lin": "linux"}
# The sections a lease answer carries, each null when the lease does not grant it.
SECTIONS = ("profile", "egress", "gpu", "captcha")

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


def masked(key: str) -> str:
    return f"{KEY_PREFIX}...{key[-4:]}"


def transient(error: ProError) -> bool:
    return isinstance(error, (ProUnavailable, RateLimited))


# ── the build, and the file it reads ─────────────────────────────────────────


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


def host_fingerprint_of(host_id: str, os_name: str, username: str) -> str:
    """SPEC-LEASE § 10.6. Telemetry naming this install; the API never refuses on it."""
    return hashlib.sha256(f"cfp-host-v1\0{host_id}\0{os_name}\0{username}".encode()).hexdigest()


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


def refusal(error: BaseException) -> Optional[str]:
    """The reason in a Pro browser's `lease refused` line, when a launch failed with one."""
    match = REFUSAL.search(str(error))
    return match.group(1) if match else None


@dataclass(frozen=True)
class ProSession:
    """What a Pro browser or persistent context exposes of its lease, as `.pro`."""

    lease_id: str
    # The captcha solver the lease grants: `endpoint` is the base URL of a
    # CaptchaKraken solve API, for the CaptchaKraken client with your Pro key.
    # None when the lease does not grant it.
    captcha: Optional[Dict[str, Any]]


# ── the lease ────────────────────────────────────────────────────────────────


class Lease:
    """
    One browser's lease: minted on creation, renewed in a daemon thread, and
    released by `release()`, which is idempotent and safe from any thread.

    `request` is what the mint asks for beyond the build and OS, each field left
    out unless set: `persona` names the GPU the identity claims, `profile` the
    profile to launch (and `warm_plan` the plan a new one is created with),
    `managed: False` asks for no managed proxy (the caller's own proxy is never
    replaced), `True` or a dict asks for one, and `gpu: False` renders on this
    machine.
    """

    def __init__(
        self,
        pro: "Pro",
        build: ProBuild,
        target_os: str,
        key: str,
        request: Optional[Dict[str, Any]] = None,
        machine: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.pro = pro
        self.build = build
        self.target_os = target_os
        self.request = dict(request or {})
        # This machine's class, sent with every mint.
        self.machine = machine
        self._key = key
        self._base = pro.api_base(build)
        self._host = pro.host_fingerprint()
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
        pro.live[str(self.path)] = self
        self._thread = threading.Thread(target=self._beat, name=f"{pro.tag}-heartbeat", daemon=True)
        self._thread.start()

    def api(
        self, method: str, route: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 30
    ) -> Dict[str, Any]:
        """Call the API with this lease's key."""
        return self.pro.call(method, route, payload, key=self._key, timeout=timeout, base=self._base)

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
        headers = {"User-Agent": self.pro.client_name(), "Authorization": f"Bearer {self._key}"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            response = requests.request(
                method, f"{self._base}{route}", params=params, data=data, headers=headers, stream=stream, timeout=timeout
            )
        except requests.RequestException as error:
            raise self.pro.unreachable(self._base, error) from None
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            raise self.pro.error(response.status_code, body if isinstance(body, dict) else {}, response.headers.get("Retry-After"))
        return response

    def heed(self, notices: Any) -> None:
        """What the API had to say about a mint."""
        self.pro.log_notices(notices)

    def _mint(self) -> None:
        log, tag = self.pro.log, self.pro.tag
        body = {
            **self.request,
            "build_hash": self.build.build_hash,
            "os": self.target_os,
            "client": self.pro.client_name(),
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
        waited, patience = 0.0, self.pro.profile_wait_s()
        while True:
            try:
                lease = self.pro.post("/api/v1/leases", body, key=self._key, base=self._base)
                break
            except ProError as error:
                if error.code == "lease_conflict":
                    # Another session holds the profile, most often the last one
                    # still committing its state: its commit releases the lease.
                    pause = min(float(error.retry_after or PROFILE_POLL_S), PROFILE_POLL_S)
                    if waited + pause > patience:
                        raise
                    if not waited:
                        log.info("%s: the profile is held by another session; waiting up to %.0f s", tag, patience)
                    time.sleep(pause)
                    waited += pause
                    continue
                delay = next(retries, None)
                if delay is None or not transient(error):
                    raise
                time.sleep(error.retry_after or delay)
        if self.lease_id and self.grants.get("egress"):
            log.warning(
                "%s: the new lease carries a new managed proxy credential; the running browser "
                "keeps the old one, so restart it to use the managed proxy again", tag
            )
        self.lease_id = lease["lease_id"]
        self.grants = {name: lease.get(name) for name in SECTIONS}
        self.heed(lease.get("notices"))
        self.account_id = int(lease.get("account_id") or token_fields(lease["token"])["account_id"])
        self._seq = 0
        self._heartbeat_s = float(lease["limits"]["heartbeat_s"])
        self._fidelity = lease["host"]["fidelity"]
        if self.path is None:
            self.path = self.pro.lease_dir() / f"{token_fields(lease['token'])['lease_id']}.json"
        skew = self.pro.check_skew(lease["server_time"])
        if abs(skew) > SKEW_REFUSE_S:
            self._post_release("error")
            raise ProClockSkew(skew, self.pro.product.title)
        self._write(lease["token"])
        self._write_render(self.grants.get("gpu"))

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
        log, tag = self.pro.log, self.pro.tag
        wait = self._next_beat()
        failing_since: Optional[float] = None
        failures = 0
        while not self._stop.wait(wait):
            try:
                answer = self.pro.post(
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
                if transient(error) or error.status == 402:
                    if failing_since is None:
                        failing_since = time.monotonic()
                    elif time.monotonic() - failing_since >= UNREACHABLE_WARN_S:
                        log.warning(
                            "%s: the API has been unreachable for %.0f s; the browser keeps "
                            "running until its lease expires",
                            tag,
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
                        log.error("%s: lease %s is gone and a new one was refused: %s", tag, self.lease_id, again)
                        return
                    failing_since, failures, wait = None, 0, self._next_beat()
                    continue
                log.error("%s: heartbeat refused, the lease will not be renewed: %s", tag, error)
                return
            self._seq += 1
            self.pro.check_skew(answer["server_time"])
            self._write(answer["token"])
            self._write_render(answer.get("gpu"))
            if answer.get("gpu") is None and self.grants.get("gpu"):
                if any(notice.get("code") == "gpu_lost" for notice in answer.get("notices") or ()):
                    log.warning(
                        "%s: remote rendering for this browser was lost; restart it with a new "
                        "lease to render remotely again", tag
                    )
            failing_since, failures, wait = None, 0, self._next_beat()

    def _post_release(self, reason: str) -> bool:
        for attempt in range(2):
            try:
                self.pro.post(f"/api/v1/leases/{self.lease_id}/release", {"reason": reason}, key=self._key, timeout=RELEASE_TIMEOUT_S, base=self._base)
                return True
            except ProError as error:
                if attempt or not transient(error):
                    self.pro.log.warning("%s: releasing lease %s failed: %s", self.pro.tag, self.lease_id, error)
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
            self.pro.live.pop(str(self.path), None)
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


# ── a launcher's client ──────────────────────────────────────────────────────


class Pro:
    """
    One launcher's client of the Pro API. `sign_in` says how a person gives it a
    key, for the messages that ask for one; `lease` is the Lease it mints.
    """

    def __init__(self, product: Product, *, sign_in: str, lease: Type[Lease] = Lease) -> None:
        self.product = product
        self.lease = lease
        # What this launcher's log lines, threads and lease folder are called.
        self.tag = f"{product.name}-pro"
        self.log = logging.getLogger(f"{product.name}.pro")
        self.not_signed_in = f"{product.title} Pro needs a key: {sign_in}."
        # The leases of this process's browsers, by the file each is in.
        self.live: Dict[str, Lease] = {}
        self._skew_warned = False
        atexit.register(self.release_all)

    def env(self, key: str) -> str:
        """The launcher's environment variable `key`, or an old name's (Product.getenv)."""
        return (self.product.getenv(key) or "").strip()

    def api_base(self, build: Optional[ProBuild] = None) -> str:
        """The API to call: <LAUNCHER>_PRO_API, else the one the build was made for, else the default."""
        return (self.env("PRO_API") or (build.api if build else None) or DEFAULT_API).rstrip("/")

    def client_name(self) -> str:
        """What this launcher signs in and mints leases as: <launcher>-python/<driver version>."""
        return f"{self.product.name}-python/{package_version('camoucore')}"

    # ── the key ──────────────────────────────────────────────────────────────

    def credential_path(self) -> Path:
        """Where the key is stored: the launcher's config folder."""
        return self.product.config_dir / CREDENTIALS

    def stored_path(self) -> Optional[Path]:
        """The stored key's file: the launcher's own, else one a sign-in under an
        old name (Product.aliases) left, so a rename does not sign anyone out."""
        for name in self.product.names:
            path = Path(user_config_dir(name)) / CREDENTIALS
            if path.exists():
                return path
        return None

    def stored_key(self) -> Optional[str]:
        """The key stored on this machine, or None."""
        path = self.stored_path()
        if path is None:
            return None
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise PermissionError(
                f"{path} can be read by other users, so it is not used. Run: chmod 600 {path}"
            )
        return json.loads(path.read_text())["api_key"]

    def resolve_key(self, explicit: Optional[str] = None) -> str:
        """The key to use: `explicit`, else <LAUNCHER>_PRO_KEY, else the stored one."""
        key = explicit or self.env("PRO_KEY") or self.stored_key()
        if not key:
            raise NotSignedIn(self.not_signed_in)
        if not key.startswith(KEY_PREFIX):
            raise NotSignedIn(f"A {self.product.title} Pro key starts with {KEY_PREFIX}. {self.not_signed_in}")
        return key

    def store_key(self, key: str) -> Path:
        path = self.credential_path()
        write_private(path, json.dumps({"api_key": key}).encode())
        return path

    def forget_key(self) -> Optional[str]:
        """Delete the stored key. Returns its masked form, or None when there was none."""
        path = self.stored_path()
        if path is None:
            return None
        key = json.loads(path.read_text())["api_key"]
        path.unlink()
        return masked(key)

    # ── the API ──────────────────────────────────────────────────────────────

    def error(self, status: int, body: Dict[str, Any], retry_after: Optional[str]) -> ProError:
        code = body.get("error")
        message = str(body.get("message") or f"HTTP {status}")
        if code == "invalid_api_key":
            message = f"{message} {self.not_signed_in}"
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

    def unreachable(self, base: str, error: BaseException) -> ProUnavailable:
        return ProUnavailable(f"The {self.product.title} Pro API at {base} could not be reached: {error}")

    def call(
        self,
        method: str,
        route: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        key: Optional[str] = None,
        timeout: float = 30,
        base: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Call the Pro API. Every failure is a ProError; ProUnavailable is the retryable kind."""
        base = base or self.api_base()
        headers = {"User-Agent": self.client_name()}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        try:
            response = requests.request(method, f"{base}{route}", json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as error:
            raise self.unreachable(base, error) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400:
            raise self.error(response.status_code, body if isinstance(body, dict) else {}, response.headers.get("Retry-After"))
        return body

    def post(
        self, route: str, payload: Dict[str, Any], *, key: Optional[str] = None, timeout: float = 30, base: Optional[str] = None
    ) -> Dict[str, Any]:
        return self.call("POST", route, payload, key=key, timeout=timeout, base=base)

    def profile_wait_s(self) -> float:
        raw = self.env("PRO_PROFILE_WAIT")
        if not raw:
            return PROFILE_WAIT_S
        try:
            return max(0.0, float(raw))
        except ValueError:
            variable = self.product.env_var("PRO_PROFILE_WAIT")
            raise ValueError(f"{variable} must be a number of seconds, not {raw!r}") from None

    def log_notices(self, notices: Any) -> None:
        """Say what the API had to say: a replaced static IP, and the like."""
        for notice in notices or ():
            if isinstance(notice, dict) and notice.get("message"):
                self.log.warning("%s: %s (%s)", self.product.name, notice["message"], notice.get("code") or "notice")

    def check_skew(self, server_time: str) -> float:
        skew = datetime.fromisoformat(server_time.replace("Z", "+00:00")).timestamp() - time.time()
        if abs(skew) > SKEW_WARN_S and not self._skew_warned:
            self._skew_warned = True
            self.log.warning(
                "%s: this machine's clock is %+.0f s off the API's; lease expiry is "
                "evaluated on this machine's clock; fix NTP",
                self.tag,
                skew,
            )
        return skew

    # ── leases ───────────────────────────────────────────────────────────────

    def lease_dir(self) -> Path:
        """SPEC-LEASE § 8.1."""
        if os.name == "nt":
            return Path(os.environ["LOCALAPPDATA"]) / self.tag / "leases"
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        return Path(runtime) / self.tag if runtime else Path.home() / ".cache" / self.tag / "leases"

    def host_fingerprint(self) -> str:
        path = self.product.cache_dir / "pro" / "host.id"
        try:
            host_id = path.read_text().strip()
        except FileNotFoundError:
            host_id = os.urandom(16).hex()
            write_private(path, host_id.encode())
        return host_fingerprint_of(host_id, HOST_OS, getpass.getuser())

    def clean_stale_leases(self) -> None:
        """Remove lease files a process that died without releasing left behind (SPEC-LEASE § 8.1)."""
        directory = self.lease_dir()
        if not directory.is_dir():
            return
        cutoff = time.time() - STALE_LEASE_S
        for path in directory.iterdir():
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except FileNotFoundError:
                continue

    def served_gpus(self, build: ProBuild, target_os: str, key: Optional[str] = None) -> FrozenSet[str]:
        """The WebGL renderers the Pro render farm draws on for this build's `target_os` ('win', 'mac', 'lin')
        identities: the only GPUs such an identity may claim. Empty when the farm draws none for that OS."""
        query = urlencode({"build_hash": build.build_hash, "os": TARGET_OS[target_os]})
        answer = self.call("GET", f"/api/v1/gpus?{query}", key=self.resolve_key(key), base=self.api_base(build))
        return frozenset(answer["renderers"])

    def acquire(
        self,
        build: ProBuild,
        target_os: str,
        key: Optional[str] = None,
        request: Optional[Dict[str, Any]] = None,
        machine: Optional[Dict[str, Any]] = None,
    ) -> Lease:
        """
        Mint a lease for a Pro build about to launch an identity of `target_os` ('win', 'mac', 'lin'),
        on this machine of class `machine`, when known.
        """
        resolved = self.resolve_key(key)
        self.clean_stale_leases()
        return self.lease(self, build, TARGET_OS[target_os], resolved, request, machine)

    def claim(self, options: Dict[str, Any]) -> Optional[Lease]:
        """The lease minted for these launch options, taken by the browser about to
        launch with them. None for a build that has none."""
        lease = self.live.get(str((options.get("env") or {}).get(LEASE_FILE_ENV)))
        if lease is None:
            return None
        if lease.claimed:
            raise ValueError(
                f"These launch options' {self.product.title} Pro lease is already held by another browser. "
                "Each browser needs its own: call launch_options() once per browser."
            )
        lease.claimed = True
        return lease

    def release_all(self) -> None:
        """Release every lease this process holds, as process exit does."""
        for lease in list(self.live.values()):
            if lease.on_abort is not None:
                try:
                    lease.on_abort(lease)
                except Exception as error:  # an exit hook must not stop the others' releases
                    self.log.warning("%s: keeping lease %s's state for the next launch failed: %s", self.tag, lease.lease_id, error)
            lease.release("driver_shutdown")

    def launch_failed(self, lease: Optional[Lease], error: BaseException) -> None:
        """
        For a launch that raised `error`: release its lease, and raise LeaseRefused
        when the browser exited because it refused the lease.
        """
        if lease:
            lease.release("error")
        reason = refusal(error)
        if reason is not None:
            raise LeaseRefused(reason, self.product.title) from error

    def attach_lease(self, lease: Lease, target: Any, event: str, *, is_async: bool = False) -> Any:
        """
        End `lease`'s session when the browser or persistent context emits `event`,
        make `close()` return only once that is done (a profile's state is synced by
        then), and expose the session as `target.pro`.
        """

        def closed(*_: Any) -> None:
            # Off the caller's thread, so an async event loop is never blocked by the
            # request; not a daemon, so the interpreter finishes it before exiting.
            try:
                threading.Thread(target=_close_quietly, args=(lease,), name=f"{self.tag}-close").start()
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


def _close_quietly(lease: Lease) -> None:
    # A failed sync has already said why; close() still raises it.
    try:
        lease.close()
    except Exception:  # nosec
        pass
