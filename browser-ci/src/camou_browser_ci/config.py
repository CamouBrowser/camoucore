"""Which browser repository is running the pipeline.

Nothing in camou_browser_ci names a browser. A repository's `ci/_util.py` calls
`configure()` once, before it imports anything else from here, and every module
reads names, paths and engine facts from the `Browser` it registered. Engine
differences are data on `Engine`, as in camoucore itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple


@dataclass(frozen=True)
class Engine:
    # "firefox" / "chromium": Playwright's browser name, and the key ci.versions
    # reads from Playwright's browsers.json.
    name: str
    # How messages name it.
    title: str
    # The engine's stock User-Agent, for checking a drawn one.
    stock_ua: "re.Pattern[str]"
    # Headers a real browser of this engine sends on a document request. Sundial's
    # edge refuses a non-browser User-Agent before the request reaches it.
    document_headers: Dict[str, str]
    # Releases of the Playwright client and the browser version each pins,
    # newest first: ci.versions falls back to these when GitHub cannot be asked.
    fallback_pins: Tuple[Tuple[str, str], ...]


FIREFOX = Engine(
    name="firefox",
    title="Firefox",
    # The groups are the rv: and Firefox/ majors.
    stock_ua=re.compile(r"^Mozilla/5\.0 \([^)]+; rv:(\d+)\.0\) Gecko/20100101 Firefox/(\d+)\.0$"),
    document_headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:134.0) Gecko/20100101 Firefox/134.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Upgrade-Insecure-Requests": "1",
    },
    fallback_pins=(
        ("v1.62.0", "153.0"),
        ("v1.61.0", "151.0"),
        ("v1.60.0", "150.0.2"),
        ("v1.59.0", "148.0.2"),
        ("v1.58.0", "146.0.1"),
    ),
)

CHROMIUM = Engine(
    name="chromium",
    title="Chromium",
    # The group is the milestone. Chrome reduces the rest of the version to .0.0.0.
    stock_ua=re.compile(
        r"^Mozilla/5\.0 \([^)]+\) AppleWebKit/537\.36 \(KHTML, like Gecko\) "
        r"Chrome/(\d+)\.0\.0\.0 Safari/537\.36$"
    ),
    document_headers={
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/158.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
    },
    fallback_pins=(
        ("v1.62.0", "151.0.7922.34"),
        ("v1.61.0", "149.0.7827.55"),
        ("v1.60.0", "148.0.7778.96"),
        ("v1.59.0", "147.0.7727.15"),
        ("v1.58.0", "145.0.7632.6"),
    ),
)

ENGINES = {e.name: e for e in (FIREFOX, CHROMIUM)}

# How a test that ran more than once in one gate is recorded.
BEST = "best"  # its best outcome: a pass on any attempt is a pass
WORST = "worst"  # its worst: one passing attempt does not undo a failing one


@dataclass(frozen=True)
class SuiteSetup:
    """What a browser's Playwright suite interpreter needs beyond the suite's own pins."""

    # Copied into the upstream checkout's async suite: the browser's own tests.
    tests_dir: Path
    # Installed after the suite's requirements, before the client release.
    requirements: Tuple[str, ...] = ()
    # `playwright install <these>`: what the client needs present to start.
    playwright_install: Tuple[str, ...] = ()
    # Modules an interpreter passed in with --python must import.
    required_modules: Tuple[str, ...] = ("pytest", "pytest_asyncio", "pytest_timeout", "yaml")
    # Called with (venv, reused) once the suite's pins are in, before the client.
    venv_hook: Optional[Callable[[Path, bool], None]] = None
    # Called with the checkout once the suite is ready.
    prepared_hook: Optional[Callable[[Path], None]] = None


@dataclass(frozen=True)
class Browser:
    # Package, binary and environment-variable name: "camoufox".
    name: str
    # How messages name it: "Camoufox".
    title: str
    engine: Engine
    # The browser repository's checkout.
    repo_root: Path
    # The HMAC salt for sundial's private vector names. Per repository and
    # constant, so ids stay comparable from one run to the next.
    id_salt: str
    # The browser under test, from `--binary` (None when not given). Raises
    # FileNotFoundError naming what to pass.
    require_binary: Callable[[Optional[Path]], Path]
    # How a test recorded twice in one gate is kept (BEST or WORST).
    retried: str = WORST
    suite: Optional[SuiteSetup] = None
    # An async context manager (binary=, os_name=, headless=, host=,
    # collect_url=) yielding the Playwright BrowserContext sundial is opened in.
    sundial_session: Optional[Callable[..., Any]] = None
    # The summary's suites, in the order they are shown.
    summary_order: Tuple[str, ...] = ()
    # The summary's closing paragraph (markdown): how the suites were run.
    summary_footer: str = ""
    # Where to find the binary, said when no `--binary` was given.
    binary_hint: str = ""
    # Directories where code belongs (the browser, its tests, CI).
    code_roots: Tuple[str, ...] = ("browser", "ci", ".github")
    # The release wrapper's PyPI and npm packages, from the repository's root.
    pypi_dir: str = "."
    npm_dir: str = "npm"
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def binary_env(self) -> str:
        return f"{self.name.upper()}_BINARY"

    @property
    def ci_dir(self) -> Path:
        return self.repo_root / "ci"


_BROWSER: Optional[Browser] = None


def configure(browser: Browser) -> Browser:
    """Register the repository's browser. Once per process; the same one again is fine."""
    global _BROWSER
    if browser.retried not in (BEST, WORST):
        raise ValueError(f"retried must be {BEST!r} or {WORST!r}, not {browser.retried!r}")
    if _BROWSER is not None and _BROWSER.name != browser.name:
        raise RuntimeError(f"camou_browser_ci is already configured for {_BROWSER.name}")
    _BROWSER = browser
    return browser


def browser() -> Browser:
    if _BROWSER is None:
        raise RuntimeError(
            "camou_browser_ci is not configured: the repository's ci/_util.py calls "
            "camou_browser_ci.configure() before importing anything else from it"
        )
    return _BROWSER
