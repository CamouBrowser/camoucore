"""Plumbing for the pipeline: paths, subprocess, JSON, hashing, logging.

Deliberately dependency-free (stdlib only) so the early steps can run on a bare
runner before anything is installed.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, NoReturn, Optional, Sequence, Tuple

from .config import browser

BROWSER = browser()
REPO_ROOT = BROWSER.repo_root
# The browser build: its upstream.sh and everything that builds from it.
BROWSER_ROOT = REPO_ROOT / "browser"
CI_DIR = BROWSER.ci_dir
SKIPLIST_PATH = CI_DIR / "skiplist.yml"

# Where a run scatters its intermediate state. Overridable so a local operator
# can keep several runs side by side, and so a sharded CI job can hand each
# shard its own directory. HARNESS_* are the names an outside harness used first.
WORK_DIR = Path(os.environ.get("CI_WORK_DIR") or os.environ.get("HARNESS_WORK_DIR") or REPO_ROOT / ".ci-work")
RESULTS_DIR = Path(
    os.environ.get("CI_RESULTS_DIR") or os.environ.get("HARNESS_EVIDENCE_DIR") or WORK_DIR / "results"
)

# The name the runners import; the results directory holds the evidence.
EVIDENCE_DIR = RESULTS_DIR

# The binary under test, when a stage is given no `--binary`.
BINARY_ENV = BROWSER.binary_env

STOCK_UA = BROWSER.engine.stock_ua


# --------------------------------------------------------------------------
# logging
# --------------------------------------------------------------------------

_START = time.monotonic()


def log(msg: str, *, level: str = "INFO") -> None:
    # stderr, so a `--json` stdout stays machine-readable and every CLI here
    # composes with a pipe. Actions shows both streams either way.
    elapsed = time.monotonic() - _START
    print(f"[{elapsed:7.1f}s] {level:<5} {msg}", file=sys.stderr, flush=True)


def die(msg: str, code: int = 1) -> NoReturn:
    log(msg, level="FATAL")
    sys.exit(code)


def group(title: str) -> None:
    """Open a collapsible section in the Actions log (a no-op elsewhere)."""
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::group::{title}", flush=True)
    else:
        log(f"--- {title} ---")


def set_output(name: str, value: str) -> None:
    """Publish a step output when running under Actions; echo otherwise."""
    log(f"output {name}={value}")
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    # Multi-line values need the heredoc form.
    with open(path, "a", encoding="utf-8") as fh:
        if "\n" in value:
            delim = f"__EOF_{hashlib.sha256(value.encode()).hexdigest()[:16]}__"
            fh.write(f"{name}<<{delim}\n{value}\n{delim}\n")
        else:
            fh.write(f"{name}={value}\n")


def summary(markdown: str) -> None:
    """Append to the Actions job summary (the human-facing proof surface)."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        print(markdown, flush=True)
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(markdown.rstrip() + "\n")


# --------------------------------------------------------------------------
# subprocess
# --------------------------------------------------------------------------


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    def combined(self) -> str:
        return (self.stdout or "") + (("\n" + self.stderr) if self.stderr else "")


def _end_group(proc: subprocess.Popen) -> None:
    # Even when the leader has exited: a child still holding its output open
    # would keep the reader waiting.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run(
    cmd: Sequence[str] | str,
    *,
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[int] = None,
    check: bool = False,
    capture: bool = True,
    tee: bool = False,
    input: Optional[str] = None,
    kill_group: bool = False,
) -> Result:
    """Run a command. Never raises on a non-zero exit unless check=True.

    The command runs in its own process group, and a timeout or an interrupt
    ends the whole group: a test run that hangs has browsers under it, and
    killing only the runner would leave them behind.

    capture=False leaves the output on the console (kill_group=True is the
    older spelling of that). tee=True echoes the captured output as it
    arrives, with stderr merged into stdout.
    """
    if kill_group:
        capture = False
    shell = isinstance(cmd, str)
    printable = cmd if shell else " ".join(shlex.quote(c) for c in cmd)
    log(f"$ {printable}" + (f"  (cwd={cwd})" if cwd else ""))

    with subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        env={**os.environ, **(env or {})},
        shell=shell,
        stdin=subprocess.PIPE if input is not None else None,
        stdout=subprocess.PIPE if capture else None,
        stderr=(subprocess.STDOUT if tee else subprocess.PIPE) if capture else None,
        text=True,
        errors="replace",
        start_new_session=True,
    ) as proc:
        expired = threading.Event()

        def expire() -> None:
            expired.set()
            _end_group(proc)

        timer = threading.Timer(timeout, expire) if timeout else None
        if timer:
            timer.start()
        try:
            if capture and tee:
                if input is not None:
                    proc.stdin.write(input)
                    proc.stdin.close()
                lines = []
                for line in proc.stdout:
                    print(line, end="", flush=True)
                    lines.append(line)
                proc.wait()
                out, err = "".join(lines), ""
            else:
                out, err = proc.communicate(input)
        except BaseException:
            _end_group(proc)
            raise
        finally:
            if timer:
                timer.cancel()

    if expired.is_set():
        log(f"TIMEOUT after {timeout}s; killed the process group of: {printable}", level="WARN")
        if check:
            die(f"command timed out: {printable}")
        return Result(124, out or "", (err or "") + f"\nTIMEOUT after {timeout}s")

    res = Result(proc.returncode, out or "", err or "")
    if check and not res.ok:
        log(res.combined()[-4000:], level="ERROR")
        die(f"command failed ({res.code}): {printable}")
    return res


# --------------------------------------------------------------------------
# json / files
# --------------------------------------------------------------------------


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        if default is not None:
            return default
        raise
    except json.JSONDecodeError as exc:
        die(f"{path} is not valid JSON: {exc}")


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True)
        fh.write("\n")


def work_dir() -> Path:
    """WORK_DIR, created, and ignoring itself so nothing in it is ever staged."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    marker = WORK_DIR / ".gitignore"
    if not marker.exists():
        marker.write_text("*\n", encoding="utf-8")
    return WORK_DIR


def gh_headers() -> Dict[str, str]:
    """GitHub API auth from the job's token, when there is one."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def http_json(url: str, *, timeout: int = 30, headers: Optional[Dict[str, str]] = None) -> Any:
    """GET a URL and parse JSON. Stdlib only so this works pre-pip.

    Asks again while the server is busy or out of reach. Any other answer, and
    the last failure, raises.
    """
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": f"{BROWSER.name}-ci", **(headers or {})})
    for wait in (5, 10, 20, 40, None):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                return json.loads(resp.read().decode("utf-8"))
        except (OSError, http.client.HTTPException) as exc:
            answered = isinstance(exc, urllib.error.HTTPError)
            if wait is None or (answered and exc.code != 429 and exc.code < 500):
                raise
            log(f"{url}: {exc}; asking again in {wait} s", level="WARN")
            time.sleep(wait)


# --------------------------------------------------------------------------
# identifiers
# --------------------------------------------------------------------------


def opaque_id(raw: str, *, salt: Optional[str] = None) -> str:
    """Stable, non-invertible id for a private test vector.

    Used for anything sourced from sundial: a vector name in a committed file
    or a workflow log is a permanent leak, an HMAC is not.
    """
    key = (salt or os.environ.get("CI_ID_SALT") or os.environ.get("HARNESS_ID_SALT") or BROWSER.id_salt).encode()
    return hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:20]


# --------------------------------------------------------------------------
# versions
# --------------------------------------------------------------------------

_VER_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def parse_version(v: str) -> Tuple[int, int, int]:
    m = _VER_RE.match(v.strip())
    if not m:
        raise ValueError(f"unparseable version: {v!r}")
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def major(v: str) -> int:
    return parse_version(v)[0]


def binary_from(arg: Optional[Path]) -> Path:
    """The browser under test: `--binary`, else $<BROWSER>_BINARY. Never a default."""
    raw = str(arg) if arg else os.environ.get(BINARY_ENV, "").strip()
    if not raw:
        raise FileNotFoundError(
            f"no browser to test: pass --binary or set {BINARY_ENV}." + (f" {BROWSER.binary_hint}" if BROWSER.binary_hint else "")
        )
    path = Path(raw).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"no browser at {path}")
    return path.resolve()


def read_upstream_sh(path: Optional[Path] = None) -> Dict[str, str]:
    """Parse upstream.sh into a dict. It is shell, but strictly key=value."""
    path = path or (BROWSER_ROOT / "upstream.sh")
    out: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out[key.strip()] = val.strip().strip("'\"")
    return out
