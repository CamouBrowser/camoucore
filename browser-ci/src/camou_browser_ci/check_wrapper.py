"""Check an installed release wrapper against camoucore's contract.

camoucore's RELEASING.md, "The wrapper packages", says what a browser
repository's `<launcher>` package (PyPI and npm) must be: camoucore.<launcher>
(npm: camoucore/<launcher>) under its own name, with no launcher code of its
own, and the browser pin that wins over camoucore's. This checks an install of
it, with the Python that has the wrapper installed (not the repository's
sources: run it outside the repository root, or the root <launcher>/ shadows
the installed one):

    <venv>/bin/python ci/check_wrapper.py [--pin-tag TAG] [--exact-camoucore] [--npm-dir DIR]

  * every public submodule of camoucore.<launcher> is the same module object as
    <launcher>.<module>, and `<launcher>` exports what camoucore.<launcher> does
    (for a launcher's old name, such as camoufox, the launcher's modules);
  * the wrapper package holds no module but its __init__ and __main__;
  * the pin the launcher reads is the wrapper's <launcher>_pin/browser-pin.json,
    or the same pin from the wrapper of another of its names installed beside
    it (with --pin-tag, naming TAG);
  * `<launcher> --help` and `python -m <launcher> --help` run camoucore's CLI;
  * --exact-camoucore: the installed camoucore is the release the wrapper pins
    (a ci/driver-ref install is a camoucore ref, whatever its version);
  * a launcher's old name (camoufox, now camoucat): its wrapper depends on any
    release of the new name's from a first one on, instead of on camoucore,
    ships no pin (the new name's wrapper does), and importing or running it
    warns once that the launcher has a new name;
  * --npm-dir DIR: in a project with the npm wrapper and camoucore installed,
    `<launcher>` exports exactly camoucore/<launcher>, the wrapper's pin wins,
    `<launcher> --help` runs and `<launcher> mcp` reaches the MCP server (an
    old name's may be the new name's command);
  * with both: the two packages are one release (npm's X.Y.Z-beta.N is PyPI's
    X.Y.Z bN, its X.Y.Z-dev.N PyPI's X.Y.Z.devN).

Standalone (stdlib only, and no configured Browser), so any interpreter can run
it; the repository's ci/check_wrapper.py passes the launcher's name.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import pkgutil
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path
from typing import List, Optional

LAUNCHER = ""
IMPL = ""
# A warning that the launcher has a new name, as camoucore.launcher.alias words it.
RENAMED = re.compile(r"Warning: \w+ is now \w+\.")


def _set_launcher(name: str) -> None:
    global LAUNCHER, IMPL
    LAUNCHER, IMPL = name, f"camoucore.{name}"


def public_modules(impl) -> List[str]:
    """Every camoucore.<launcher> module a user can import: no leading underscore, plus __version__.

    For a launcher's old name (camoucore.camoufox, whose files are only its
    __init__ and __main__), the modules of the launcher it is.
    """
    launcher = importlib.import_module(importlib.import_module(f"{impl.__name__}.__version__").__package__)
    names = {m.name for m in pkgutil.iter_modules(launcher.__path__) if not m.name.startswith("_")}
    return sorted(names | {"__version__"})


def check_python(pin_tag: Optional[str], exact: bool, scratch: Path) -> List[str]:
    from importlib import metadata

    problems: List[str] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        wrapper = importlib.import_module(LAUNCHER)
    impl = importlib.import_module(IMPL)
    wrapper_dir = Path(wrapper.__file__).parent
    # The launcher's name: another for an old name's wrapper.
    current = importlib.import_module(f"{IMPL}.product").PRODUCT.name
    renamed = current != LAUNCHER
    warned = len([w for w in caught if RENAMED.search(f"Warning: {w.message}")])
    if warned != (1 if renamed else 0):
        problems.append(f"importing {LAUNCHER} warned of a rename {warned} times, expected {int(renamed)}")

    for name in public_modules(impl):
        try:
            alias = importlib.import_module(f"{LAUNCHER}.{name}")
        except ImportError as err:
            problems.append(f"{LAUNCHER}.{name} does not import ({err}): the wrapper does not alias it")
            continue
        if alias is not importlib.import_module(f"{IMPL}.{name}"):
            problems.append(f"{LAUNCHER}.{name} is not {IMPL}.{name}")
    # The package aliases every module; a file of its own would be launcher
    # code outside camoucore (or a stub left over from the per-module form).
    for stray in sorted(wrapper_dir.glob("*.py")):
        if stray.stem not in ("__init__", "__main__"):
            problems.append(f"{stray.name}: the wrapper holds only __init__.py and __main__.py")
    if wrapper.__all__ != impl.__all__:
        problems.append(f"{LAUNCHER}.__all__ differs from {IMPL}.__all__")
    problems += [f"{LAUNCHER}.{n} is not {IMPL}.{n}" for n in impl.__all__
                 if getattr(wrapper, n, None) is not getattr(impl, n)]
    # One copy of each module: nothing loaded a second time under the wrapper's name.
    twice = [m for m in sys.modules if m.startswith(f"{LAUNCHER}.") and sys.modules[m].__name__ == m]
    if twice:
        problems.append(f"loaded twice, as wrapper modules: {', '.join(sorted(twice))}")

    browser_pin = importlib.import_module(f"{IMPL}.browser_pin")
    from importlib.resources import files

    # An old name's wrapper ships no pin: the wrapper it depends on does.
    ours = Path(str(files(f"{current}_pin") / "browser-pin.json"))
    if renamed and (wrapper_dir.parent / f"{LAUNCHER}_pin").exists():
        problems.append(f"{LAUNCHER}_pin: an old name's wrapper ships no pin; {current}'s does")
    # The wrapper's pin wins when it names a build. An empty one (`{}`, the
    # repository's copy before the release stamps it) leaves the driver's own
    # pin in force when that names one (camoucore's browser_pin.pin_file).
    # With wrappers for several of the launcher's names installed (camoufox and
    # camoucat), it reads the first name's pin: one release's, the same as ours.
    expected = expected_pin_file(ours, Path(str(browser_pin.PIN_FILE)))
    if not same_pin(Path(browser_pin.pin_file()), expected):
        problems.append(f"the launcher reads {browser_pin.pin_file()}, not {expected}'s pin: "
                        "the wrapper's pin wins when it names a build, else the driver's")
    if pin_tag is not None:
        pin = browser_pin.load_pin()
        if pin is None or pin.tag != pin_tag:
            problems.append(f"the launcher's pin is {pin and pin.tag}, expected {pin_tag}")

    requires = metadata.requires(LAUNCHER) or []
    if renamed:
        if not any_later_release(dependencies(requires), current):
            problems.append(f"{LAUNCHER} depends on {requires}; an old name's wrapper depends on {current}>=X.Y.Z alone")
        requires = metadata.requires(current) or []
    pinned = [r for r in requires if re.match(r"camoucore\s*\(?==", r)]
    if len(pinned) != 1:
        problems.append(f"{current}'s metadata does not pin exactly one camoucore: {requires}")
    elif exact:
        want = re.search(r"==\s*([^\s);]+)", pinned[0])[1]
        if metadata.version("camoucore") != want:
            problems.append(f"camoucore {metadata.version('camoucore')} is installed; the wrapper pins {want}")

    # Out of the repository, so its <launcher>/ does not shadow the installed one.
    bindir = Path(sys.executable).parent
    script = shutil.which(LAUNCHER, path=str(bindir)) or shutil.which(LAUNCHER)
    commands = {f"python -m {LAUNCHER}": [sys.executable, "-m", LAUNCHER, "--help"]}
    if script:
        commands[LAUNCHER] = [script, "--help"]
    else:
        problems.append(f"no `{LAUNCHER}` console script beside {sys.executable}")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for what, cmd in commands.items():
        out = subprocess.run(cmd, cwd=scratch, env=env, capture_output=True, text=True)
        if out.returncode != 0 or "fetch" not in out.stdout:
            problems.append(f"`{what} --help` failed ({out.returncode}): {out.stderr.strip()[-400:]}")
        elif len(RENAMED.findall(out.stderr)) != (1 if renamed else 0):
            problems.append(f"`{what} --help` warned of a rename {len(RENAMED.findall(out.stderr))} times, "
                            f"expected {int(renamed)}: {out.stderr.strip()[-400:]}")
    print(f"python: {LAUNCHER} {metadata.version(LAUNCHER)} -> camoucore {metadata.version('camoucore')}, "
          f"{len(public_modules(impl))} modules aliased, pin {ours}")
    return problems


def pin_names_build(path: Path) -> bool:
    """Whether the pin file at `path` names a build (has a tag); an empty,
    missing or unreadable one does not."""
    try:
        return bool(json.loads(path.read_text()).get("tag"))
    except (OSError, ValueError, AttributeError):
        return False


def dependencies(requires: List[str]) -> List[str]:
    """A distribution's requirements outside its extras, without spaces or
    parentheses: `camoucat (==1.0)` (poetry) and `camoucat==1.0` (setuptools)
    are both `camoucat==1.0`."""
    return [re.sub(r"[\s()]", "", r) for r in requires if not re.search(r";\s*extra\s*==", r)]


def any_later_release(requires: List[str], name: str) -> bool:
    """Whether `requires` is `name` from one release on, and nothing else."""
    return len(requires) == 1 and re.fullmatch(rf"{re.escape(name)}>=\d[\w.-]*", requires[0]) is not None


def same_pin(read: Path, expected: Path) -> bool:
    """Whether the pin file at `read` holds the pin at `expected` (both exist)."""
    try:
        return json.loads(read.read_text(encoding="utf-8")) == json.loads(expected.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def expected_pin_file(wrapper: Path, driver: Path) -> Path:
    """The pin file the launcher must read: the wrapper's when it names a
    build, or when the driver's does not either; else the driver's."""
    return wrapper if pin_names_build(wrapper) or not pin_names_build(driver) else driver


NODE_PROBE = r"""
import { createRequire } from "node:module";
const require = createRequire(process.cwd() + "/");
const [launcher, pinTag] = process.argv.slice(1);
const problems = [];
const impl = await import(`camoucore/${launcher}`);
const wrapper = await import(launcher);
const a = Object.keys(impl).sort(), b = Object.keys(wrapper).sort();
if (JSON.stringify(a) !== JSON.stringify(b)) problems.push(`${launcher} exports differ from camoucore/${launcher}`);
for (const k of a) if (wrapper[k] !== impl[k]) problems.push(`${launcher}.${k} is not camoucore/${launcher}'s`);
// The launcher's name: another for an old name's wrapper, which ships no pin
// and depends on the new name's wrapper, which does.
const { PRODUCT } = await import(`camoucore/${launcher}/product.js`);
const name = PRODUCT.name, renamed = name !== launcher;
const pin = require(`${name}/${name}_pin/browser-pin.json`);
const { loadPin } = await import(`camoucore/${launcher}/browser-pin.js`);
const read = loadPin();
// The wrapper's pin wins when it names a build; an empty one leaves the driver's in force.
if (pin.tag && read?.tag !== pin.tag) problems.push(`the launcher reads pin ${read?.tag}, the wrapper ships ${pin.tag}`);
if (pinTag && pin.tag !== pinTag) problems.push(`the wrapper pins ${pin.tag}, expected ${pinTag}`);
const own = require(`${launcher}/package.json`), core = require("camoucore/package.json");
const ours = renamed ? require(`${name}/package.json`) : own;
if (renamed && own.exports?.[`./${launcher}_pin/browser-pin.json`]) problems.push(`${launcher} ships a pin; an old name's wrapper does not`);
if (ours.dependencies?.camoucore !== core.version) problems.push(`camoucore ${core.version} is installed; the wrapper pins ${ours.dependencies?.camoucore}`);
if (ours.peerDependencies?.["playwright-core"] !== core.peerDependencies?.["playwright-core"])
  problems.push(`playwright-core peer ${ours.peerDependencies?.["playwright-core"]} != camoucore's ${core.peerDependencies?.["playwright-core"]}`);
console.log(JSON.stringify({ problems, wrapper: own.version, camoucore: core.version, exports: a.length, pin: pin.tag ?? null, renamed, name,
  requires: Object.entries(own.dependencies ?? {}).map(([k, v]) => k + v) }));
"""


def check_npm(npm_dir: Path, pin_tag: Optional[str], exact: bool) -> List[str]:
    problems: List[str] = []
    out = subprocess.run(["node", "--input-type=module", "-e", NODE_PROBE, LAUNCHER, pin_tag or ""],
                         cwd=npm_dir, capture_output=True, text=True)
    if out.returncode != 0:
        return [f"npm: the probe failed: {out.stderr.strip()[-800:]}"]
    report = json.loads(out.stdout.strip().splitlines()[-1])
    for p in report["problems"]:
        # A ci/driver-ref install is a camoucore ref, whatever version it carries.
        if not exact and p.startswith("camoucore ") and "the wrapper pins" in p:
            continue
        problems.append(f"npm: {p}")
    if report["renamed"] and not any_later_release(report["requires"], report["name"]):
        problems.append(f"npm: {LAUNCHER} depends on {report['requires']}; "
                        f"an old name's wrapper depends on {report['name']}>=X.Y.Z alone")
    bin_ = npm_dir / "node_modules" / ".bin" / LAUNCHER
    helped = subprocess.run([str(bin_), "--help"], cwd=npm_dir, capture_output=True, text=True)
    if helped.returncode != 0 or "fetch" not in helped.stdout:
        problems.append(f"npm: `{LAUNCHER} --help` failed ({helped.returncode}): {helped.stderr.strip()[-400:]}")
    elif len(RENAMED.findall(helped.stderr)) != (1 if report["renamed"] else 0):
        problems.append(f"npm: `{LAUNCHER} --help` warned of a rename {len(RENAMED.findall(helped.stderr))} "
                        f"times, expected {int(report['renamed'])}: {helped.stderr.strip()[-400:]}")
    # A stray positional: the MCP server refuses with its usage before loading
    # anything, so this needs no browser.
    mcp = subprocess.run([str(bin_), "mcp", "extra"], cwd=npm_dir, capture_output=True, text=True)
    if mcp.returncode != 2 or not re.search(rf"usage: ({LAUNCHER}|{report['name']}) mcp", mcp.stderr):
        problems.append(f"npm: `{LAUNCHER} mcp` did not reach the MCP server ({mcp.returncode}): "
                        f"{mcp.stderr.strip()[-400:]}")
    print(f"npm: {LAUNCHER} {report['wrapper']} -> camoucore {report['camoucore']}, "
          f"{report['exports']} exports, pin {report['pin']}")
    return problems


def as_pep440(npm_version: str) -> str:
    """One release, spelled for each registry: npm's 0.5.10-beta.3 is PyPI's
    0.5.10b3, and its 0.2.0-dev.1 PyPI's 0.2.0.dev1 (the repositories' ci/release.py)."""
    version = re.sub(r"-beta\.(\d+)$", r"b\1", npm_version)
    return re.sub(r"-dev\.(\d+)$", r".dev\1", version)


def check_lockstep(npm_dir: Path) -> List[str]:
    """The npm wrapper's version is the Python wrapper's, in PyPI's spelling."""
    from importlib import metadata

    npm = json.loads((npm_dir / "node_modules" / LAUNCHER / "package.json").read_text())["version"]
    py = metadata.version(LAUNCHER)
    if as_pep440(npm) != py:
        return [f"npm {LAUNCHER} {npm} is not PyPI {LAUNCHER} {py}: the two wrappers release under one version"]
    return []


def main(argv: Optional[List[str]] = None, *, launcher: str) -> int:
    _set_launcher(launcher)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pin-tag", help="the browser tag the installed pin must name")
    ap.add_argument("--exact-camoucore", action="store_true",
                    help="the installed camoucore must be the version the wrapper pins")
    ap.add_argument("--npm-dir", type=Path, help="a project with the npm wrapper installed")
    ap.add_argument("--no-python", action="store_true", help="check only the npm install")
    args = ap.parse_args(argv)
    problems: List[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        if not args.no_python:
            problems += check_python(args.pin_tag, args.exact_camoucore, Path(scratch))
    if args.npm_dir:
        problems += check_npm(args.npm_dir.resolve(), args.pin_tag, args.exact_camoucore)
        if not args.no_python:
            problems += check_lockstep(args.npm_dir.resolve())
    for p in problems:
        print(f"::error::{LAUNCHER} wrapper: {p}", file=sys.stderr)
    if not problems:
        print(f"the {LAUNCHER} wrapper is camoucore's launcher")
    return 1 if problems else 0

