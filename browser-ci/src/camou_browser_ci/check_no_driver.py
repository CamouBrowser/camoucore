"""Fail when driver (launcher) code comes back into a browser repository.

A browser's driver -- the Python and TypeScript launcher, its fingerprint data,
CLI and MCP server -- lives in https://github.com/CamouBrowser/camoucore and
ships in the one `camoucore` package, as camoucore.<launcher> (npm:
camoucore/<launcher>). The browser repository is the browser plus the
`<launcher>` release wrapper, which is that launcher under its own name and
nothing else: an `__init__.py` that is camoucore's wrapper-init.py byte for
byte, a `__main__.py`, an exact camoucore pin and
<launcher>_pin/browser-pin.json (camoucore's RELEASING.md, "The wrapper
packages"). Launcher code added there would drift from the real launcher, so a
pull request that adds any fails here, pointing at camoucore.

    python3 -m ci.check_no_driver            # the tracked files of this checkout
"""

from __future__ import annotations

import io
import re
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, List, Optional, Set

from .pair import driver_ref
from .util import BROWSER, REPO_ROOT, WORK_DIR, log, run

CAMOUCORE = "https://github.com/CamouBrowser/camoucore"
LAUNCHER = BROWSER.name
PIN_PACKAGE = f"{LAUNCHER}_pin"
# The wrapper's packages: pyproject.toml, <launcher>/ and <launcher>_pin/ are
# in PYPI, package.json in NPM.
PYPI = PurePosixPath(BROWSER.pypi_dir)
NPM = PurePosixPath(BROWSER.npm_dir)
WRAPPER_INIT = Path(__file__).with_name("wrapper-init.py")
# Copies of this package's files that a browser repository carries, byte for
# byte: the wrapper's __init__.py, and ci/_bootstrap.py, which fetches this
# package and so cannot come from it.
COPIES = {
    str(PYPI / LAUNCHER / "__init__.py"): WRAPPER_INIT,
    "ci/_bootstrap.py": Path(__file__).with_name("bootstrap.py"),
}

# Where the old in-tree drivers lived: nothing may be tracked under them.
DRIVER_DIRS = ("python", "typescript", "pythonlib", "src")
# Source suffixes a launcher module would have.
CODE_SUFFIXES = (".py", ".pyi", ".ts", ".mts", ".cts", ".js", ".mjs", ".cjs")
# Code is fine here: the browser, its tests and tools, and the CI pipeline.
CODE_ROOTS = BROWSER.code_roots
# The whole of the release wrapper, file by file: anything else under these
# directories is driver code in the wrong place.
WRAPPER = {
    PYPI / LAUNCHER: {"__init__.py", "__main__.py", "LICENSE"},
    PYPI / PIN_PACKAGE: {"__init__.py", "browser-pin.json"},
    NPM: {"index.js", "index.d.ts", "cli.js", "package.json", "README.md", "LICENSE",
          f"{PIN_PACKAGE}/browser-pin.json"},
}
MAIN = f'''from camoucore.{LAUNCHER}.__main__ import cli

if __name__ == "__main__":
    cli()
'''


def violation(rel: str, read: Callable[[str], Optional[str]] = lambda rel: None) -> Optional[str]:
    """Why tracked path `rel` is driver code, or None. `read` gives a file's text."""
    path = PurePosixPath(rel)
    parts = path.parts
    top = parts[0]
    if len(parts) > 1 and top in DRIVER_DIRS:
        return f"{top}/ is where the driver used to live"
    if rel in COPIES and read(rel) != COPIES[rel].read_text(encoding="utf-8"):
        return (f"{rel} is camoucore's browser-ci/src/camou_browser_ci/{COPIES[rel].name}, "
                "byte for byte, at ci/browser-ci-ref; copy it from there")
    for folder, files in WRAPPER.items():
        if not path.is_relative_to(folder) or path == folder:
            continue
        if str(path.relative_to(folder)) not in files:
            return f"the release wrapper's {folder}/ holds only {', '.join(sorted(files))}"
        if path == PYPI / LAUNCHER / "__main__.py" and read(rel) != MAIN:
            return f"the wrapper's __main__.py runs camoucore.{LAUNCHER}'s CLI and nothing else"
        return None
    if rel.endswith(CODE_SUFFIXES) and not any(path.is_relative_to(root) for root in CODE_ROOTS):
        return "launcher code belongs in the driver"
    return None


def _read(rel: str) -> Optional[str]:
    try:
        return (REPO_ROOT / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def violations(paths: Iterable[str], read: Callable[[str], Optional[str]] = _read) -> List[str]:
    return [f"{p}: {why}" for p in paths if (why := violation(p, read))]


# `from <launcher>.<module> import ...` / `import <launcher>.<module>` in Python code.
IMPORT = re.compile(rf"^[ \t]*(?:from|import)[ \t]+{LAUNCHER}\.([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)


def camoucore_ref(root: Path = REPO_ROOT) -> str:
    """The camoucore this checkout runs: ci/driver-ref, else the release pyproject.toml pins."""
    ref = driver_ref(root)
    if ref:
        return ref
    found = re.search(r'"camoucore\s*==\s*([^"\s;]+)"', (root / PYPI / "pyproject.toml").read_text(encoding="utf-8"))
    if not found:
        raise SystemExit(f"{PYPI / 'pyproject.toml'} pins no camoucore release (\"camoucore==X.Y.Z\")")
    return f"v{found[1]}"


def launcher_modules(ref: str, fetch: Optional[Callable[[str], bytes]] = None) -> Set[str]:
    """The modules of camoucore.<launcher> at `ref` (a tag, branch or commit).

    Read from camoucore's sources at that ref, so it needs no install and no
    camoucore on this interpreter: python/<launcher>/src/ holds the subpackage.
    """
    cache = WORK_DIR / "camoucore-modules" / f"{LAUNCHER}-{re.sub(r'[^A-Za-z0-9._-]', '_', ref)}.txt"
    if fetch is None and cache.exists():
        return set(cache.read_text(encoding="utf-8").split())
    url = f"https://codeload.github.com/CamouBrowser/camoucore/tar.gz/{ref}"
    log(f"reading camoucore.{LAUNCHER}'s modules at {ref}")
    if fetch is None:
        with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310
            data = resp.read()
    else:
        data = fetch(url)
    found: Set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for name in tar.getnames():
            parts = PurePosixPath(name).parts
            # <root>/python/<launcher>/src/<module>.py or <module>/__init__.py
            if len(parts) < 5 or parts[1:4] != ("python", LAUNCHER, "src"):
                continue
            if len(parts) == 5 and parts[4].endswith(".py"):
                found.add(parts[4][:-3])
            elif len(parts) == 6 and parts[5] == "__init__.py":
                found.add(parts[4])
    if not found:
        raise SystemExit(f"camoucore at {ref} has no python/{LAUNCHER}/src/ modules")
    if fetch is None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("\n".join(sorted(found)) + "\n", encoding="utf-8")
    return found


def unaliased_imports(
    paths: Iterable[str],
    modules: Set[str],
    read: Callable[[str], Optional[str]] = _read,
) -> List[str]:
    """Imports of a <launcher>.<module> that camoucore.<launcher> does not have.

    The wrapper aliases camoucore.<launcher>'s modules and nothing else; a
    browser test that imports a camoucore core module (virtdisplay,
    fpgen_model, ...) under the launcher's name fails at run time, often only
    on the runner that reaches it, so it fails here instead. Import it from
    camoucore.
    """
    found = []
    for rel in paths:
        if not rel.endswith(".py") or PurePosixPath(rel).parts[0] not in CODE_ROOTS:
            continue
        text = read(rel) or ""
        for match in IMPORT.finditer(text):
            if match[1] not in modules:
                line = text.count("\n", 0, match.start()) + 1
                found.append(f"{rel}:{line}: {LAUNCHER}.{match[1]} is not a camoucore.{LAUNCHER} module "
                             f"the wrapper aliases; import it from camoucore")
    return found


def main(argv: Optional[List[str]] = None) -> int:
    del argv
    paths = run(["git", "ls-files"], cwd=REPO_ROOT, check=True).stdout.splitlines()
    found = violations(paths)
    unaliased = unaliased_imports(paths, launcher_modules(camoucore_ref()))
    for line in unaliased:
        print(f"::error file={line.split(':', 1)[0]}::{line}")
    if not found:
        if not unaliased:
            print("no driver code in this repository")
        return 1 if unaliased else 0
    for line in found:
        print(f"::error file={line.split(':', 1)[0]}::{line}. Driver and launcher changes "
              f"go to {CAMOUCORE} (see CONTRIBUTING.md).")
    print(f"\n{len(found)} driver file(s) here. The {LAUNCHER} driver lives in {CAMOUCORE}; "
          "this repository is the browser and the release wrapper. Open the change there, "
          f"and pin the released camoucore in {PYPI / 'pyproject.toml'} and {NPM / 'package.json'} "
          "(or set ci/driver-ref to test an unreleased camoucore ref).", file=sys.stderr)
    return 1
