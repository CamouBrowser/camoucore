"""Work out which browser this run tests, and which Playwright suite tests it.

Called by every entry point, so every run agrees on what "the tests" means:

  pull request      browser comes from upstream.sh; suite is whichever released
                    playwright-python tag targets that engine generation.
  another build     `--browser-version` names the engine version it was built
                    from (an outside harness moving to a new one passes it),
                    and the same resolution runs against that instead.

Suite selection is "newest released tag whose pinned engine is not ahead of
ours, and which is below the Playwright ceiling in the npm wrapper's package.json".
Playwright's pin and the browser's engine rarely match exactly (Playwright
trails Firefox, and runs a few milestones ahead of stable Chromium), so
requiring an exact match would mean no suite at all for most of a release
cycle; taking a newer suite than the browser would mean testing against an
automation contract this build does not have. Newest-not-ahead is the one that
is both available and honest.

Run:
    python3 -m ci.versions --json
    python3 -m ci.versions --browser-version <engine version> --json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import urllib.error
from importlib.machinery import PathFinder
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .util import (
    BROWSER,
    REPO_ROOT,
    gh_headers,
    http_json,
    log,
    major,
    parse_version,
    read_upstream_sh,
    set_output,
)

BROWSERS_JSON = "https://raw.githubusercontent.com/microsoft/playwright/{ref}/packages/playwright-core/browsers.json"
TAGS_API = "https://api.github.com/repos/microsoft/playwright-python/tags?per_page=100"
# The wrapper's playwright-core peer range, which ci/check_wrapper.py holds equal
# to camoucore's (and camoucore holds equal to its Python `playwright` cap).
CEILING_FILE = f"{BROWSER.npm_dir}/package.json"
_CEILING = re.compile(r'^<\s*([0-9][0-9.]*)$')

ENGINE = BROWSER.engine
# The key the chosen pin is published under: "playwright_firefox".
PINNED_KEY = f"playwright_{ENGINE.name}"

# Consulted only when the network is unavailable or GitHub is rate-limiting an
# unauthenticated runner. Deliberately short: it is a floor, not a source of
# truth, and a stale entry here is better than a run that cannot start.
FALLBACK_PINS: Tuple[Tuple[str, str], ...] = ENGINE.fallback_pins


def released_tags(limit: int = 40) -> List[str]:
    """Final playwright-python tags, newest first."""
    tags = http_json(TAGS_API, headers=gh_headers())
    parsed: List[Tuple[Tuple[int, int, int], str]] = []
    for tag in tags:
        name = tag.get("name", "")
        if not name.startswith("v") or any(m in name for m in ("alpha", "beta", "rc", "next", "-")):
            continue
        try:
            parsed.append((parse_version(name[1:]), name))
        except ValueError:
            continue
    parsed.sort(reverse=True)
    return [name for _, name in parsed[:limit]]


def engine_pinned_by(tag: str) -> Optional[str]:
    """The engine's browserVersion a Playwright tag ships against, None if it names none.

    A fetch that fails raises. Read as "none", it dropped the suite this browser
    should be tested with, and the run went on with another one.
    """
    try:
        data = http_json(BROWSERS_JSON.format(ref=tag))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # Some playwright-python releases have no Playwright tag of their number.
        log(f"Playwright {tag} has no browsers.json; leaving it out", level="WARN")
        return None
    for browser in data.get("browsers", []):
        if browser.get("name") == ENGINE.name:
            return browser.get("browserVersion")
    return None


def pins(below: Optional[Tuple[int, int, int]] = None, limit: int = 10) -> List[Tuple[str, str]]:
    """[(playwright tag, engine version)] of the newest releases under `below`, newest first.

    The ceiling applies before the limit. The other way around, newer releases
    push every suite the launcher allows off the list.
    """
    def allowed(tag: str) -> bool:
        return below is None or parse_version(tag.lstrip("v")) < below

    try:
        tags = released_tags()
    except Exception as exc:  # noqa: BLE001
        log(f"could not reach the Playwright tag list ({exc}); using the built-in table", level="WARN")
        return [(tag, pinned) for tag, pinned in FALLBACK_PINS if allowed(tag)]
    dropped = [tag for tag in tags if not allowed(tag)]
    if dropped:
        log(f"ignoring {', '.join(dropped)}: at or above the launcher's playwright ceiling ({CEILING_FILE})")
    found = ((tag, engine_pinned_by(tag)) for tag in [tag for tag in tags if allowed(tag)][:limit])
    return [(tag, pinned) for tag, pinned in found if pinned]


def client_ceiling() -> Optional[Tuple[int, int, int]]:
    """The Playwright version the launcher refuses to go to, or None if unpinned.

    The launcher's server module imports `playwright._impl._driver`, a private
    API with no compatibility guarantee, and every Playwright minor is free to
    change the browser protocol and launch switches. The launcher pins a ceiling
    for that reason, and a suite run above it
    would be testing the browser against a client its own package will not
    install -- a green run that proves nothing a user can reproduce.
    """
    try:
        peers = json.loads((REPO_ROOT / CEILING_FILE).read_text(encoding="utf-8")).get("peerDependencies", {})
    except (OSError, ValueError):
        return None
    found = _CEILING.match(peers.get("playwright-core", "").strip())
    if not found:
        return None
    try:
        return parse_version(found.group(1))
    except ValueError:
        return None


def resolve(
    *,
    browser_version: Optional[str] = None,
    playwright_tag: Optional[str] = None,
) -> Dict[str, str]:
    """Everything a run needs to know about versions."""
    upstream = read_upstream_sh()
    browser_version = browser_version or upstream.get("version", "")
    release = upstream.get("release", "")
    if not browser_version:
        raise SystemExit("could not determine a browser version; upstream.sh has no `version`")

    if playwright_tag:
        pinned = engine_pinned_by(playwright_tag) or ""
        chosen = (playwright_tag, pinned)
        note = f"pinned explicitly to {playwright_tag}, which targets {ENGINE.title} {pinned or '?'}"
    else:
        ours = major(browser_version)
        # Only suites under the client ceiling the launcher pins: a newer one
        # installs a client the shipped package forbids, and whatever the driver
        # changed in between reads as a browser bug.
        ceiling = client_ceiling()
        available = pins(below=ceiling)
        if not available:
            limit = f" below {'.'.join(map(str, ceiling))} ({CEILING_FILE})" if ceiling else ""
            raise SystemExit(f"no Playwright release{limit} names a {ENGINE.title} to test with")
        # Newest suite that is not ahead of the browser we are testing.
        eligible = [(t, f) for t, f in available if major(f) <= ours]

        if eligible:
            chosen = max(eligible, key=lambda tf: parse_version(tf[1]))
            note = (
                f"the newest released suite not ahead of {ENGINE.title} {ours} "
                f"(it targets {ENGINE.title} {chosen[1]})"
            )
        else:
            # Every known suite is newer than this browser -- an old branch, or
            # an engine so new nothing targets it yet. Take the oldest available
            # rather than refusing to test at all, and say so loudly.
            chosen = min(available, key=lambda tf: parse_version(tf[1]))
            note = (
                f"no suite targets {ENGINE.title} {ours} or older; falling back to the oldest "
                f"available ({chosen[0]}, {ENGINE.title} {chosen[1]}). Expect conformance noise."
            )
            log(note, level="WARN")

    ours_display = major(browser_version)
    resolved = {
        "browser_version": browser_version,
        "browser_release": release,
        "playwright_tag": chosen[0],
        PINNED_KEY: chosen[1],
        "note": note,
    }
    log(
        f"testing {BROWSER.title} {browser_version} ({release or 'no release tag'}), built on "
        f"{ENGINE.title} {ours_display}, against Playwright {chosen[0]} -- {note}"
    )
    return resolved


def upstream_mismatch(browser_version: Optional[str]) -> Optional[str]:
    """Complain if a requested version is not the one the build will produce.

    Only suite SELECTION follows `--browser-version`. The build does not: both
    `ci.run_build` and `make` read upstream.sh, and the fetch path downloads
    whatever the Python launcher considers current. So asking for a version the branch
    does not pin gets you the old browser tested against the new suite -- the
    exact inversion of the intent, and silent.

    The legitimate flow has no mismatch in it: an engine bump edits upstream.sh
    on its branch, and resolution then reads that by default. This exists to
    catch the other case before it produces a meaningless green run.
    """
    if not browser_version:
        return None
    pinned = (read_upstream_sh().get("version") or "").strip()
    if not pinned or pinned == browser_version.strip():
        return None
    return (
        f"asked to test {ENGINE.title} {browser_version}, but upstream.sh pins {pinned}. "
        "The build follows upstream.sh, so this would compile "
        f"{pinned} and judge it against the suite chosen for {browser_version}. "
        "Bump upstream.sh on the branch instead -- that is what an upgrade is."
    )


def installed_pin_tag() -> Optional[str]:
    """The browser release tag the installed launcher is pinned to, or None.

    What `ci.release stamp --browser-tag` wrote before a fetch: the browser
    repository's `<name>_pin/browser-pin.json` and the driver's own
    `camoucore/<name>/browser-pin.json`. The browser repository's checkout is
    left out: its `<name>_pin` is a development copy (`{}`), and the CI step
    runs from the checkout, so a plain import would find that one first. An
    empty pin never hides one that names a build, as in the launcher.
    """
    name = BROWSER.name
    search = [p for p in sys.path if Path(p or ".").resolve() != REPO_ROOT.resolve()]
    folders: List[str] = []
    spec = PathFinder.find_spec(f"{name}_pin", search)
    if spec is not None and spec.submodule_search_locations:
        folders += list(spec.submodule_search_locations)
    try:
        driver = importlib.util.find_spec(f"camoucore.{name}")
    except (ImportError, ValueError):
        driver = None
    if driver is not None and driver.submodule_search_locations:
        folders += list(driver.submodule_search_locations)
    for folder in folders:
        try:
            data = json.loads((Path(folder) / "browser-pin.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tag = data.get("tag") if isinstance(data, dict) else None
        if tag:
            return str(tag)
    return None


def fetched_build(fetched: str) -> Optional[str]:
    """`<version>-<build>` out of `<launcher> active` (`official/stable/159.0-beta.43 (9315ff33)`)."""
    words = (fetched or "").split()
    if not words:
        return None
    build = words[0].rsplit("/", 1)[-1].lstrip("v")
    return build if re.fullmatch(r"\d+(?:\.\d+)*-[A-Za-z]+\.\d+", build) else None


def fetched_tag_mismatch(fetched: str, pinned_tag: str) -> Optional[str]:
    """The fetched build must be exactly the release the driver is pinned to.

    The engine generation alone let a fetch that ignored its pin pass: CI
    pinned prerelease v159.0-beta.44, fetch installed the stable channel's
    v159.0-beta.43, the generation (159) agreed, and the patch guards then
    failed on patches beta.43 does not have (camoucat#1186).
    """
    got = fetched_build(fetched)
    want = pinned_tag.strip().lstrip("v")
    if got is None:
        return f"could not read a build out of the fetched browser: {fetched!r}"
    if got == want:
        return None
    return (
        f"fetched {BROWSER.title} v{got}, but the driver is pinned to {pinned_tag}. "
        "`fetch` must install exactly the pinned release; a different build is "
        "not the one this run is meant to test."
    )


def fetched_mismatch(fetched: str, expected: str) -> Optional[str]:
    """The published build must be the engine generation the suite was chosen for.

    The fetch path does not build; it downloads the current release, which
    is the right browser to judge a launcher change against -- it is what users
    run. But the suite comes from upstream.sh, and during an upgrade window those
    two part company: upstream.sh moves to the new engine before any build of it
    is published, so a launcher-only pull request would fetch the OLD browser and test it against
    the NEW suite.

    Release drift inside a generation is fine and expected (beta.30 vs beta.31
    does not change which Playwright tag is right). A generation apart is not.
    """
    found = re.search(r"(\d+(?:\.\d+)*)", fetched or "")
    if not found:
        return f"could not read a version out of the fetched build: {fetched!r}"
    try:
        got, want = major(found.group(1)), major(expected)
    except ValueError:
        return f"could not compare fetched {fetched!r} with expected {expected!r}"
    if got == want:
        return None
    return (
        f"fetched {BROWSER.title} {found.group(1)} ({ENGINE.title} {got}), but the suite was chosen "
        f"for {ENGINE.title} {want}. A launcher-only run tests the published release, and no "
        f"release of {ENGINE.title} {want} is published yet. Wait for one, or let this run "
        "build from source instead."
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-version", help="override the version from upstream.sh")
    parser.add_argument("--playwright-tag", help="pin the suite instead of resolving one")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--check-fetched",
        metavar="VERSION",
        help="fail if this fetched build is a different engine generation than the suite, "
        "or not exactly the release the installed driver is pinned to",
    )
    parser.add_argument(
        "--pinned-tag",
        metavar="TAG",
        help="with --check-fetched: the release tag the fetch must have installed "
        "(default: the installed driver's browser pin, if it has one)",
    )
    parser.add_argument(
        "--check-upstream",
        action="store_true",
        help="fail if --browser-version disagrees with upstream.sh",
    )
    args = parser.parse_args(argv)

    if args.check_fetched:
        upstream = read_upstream_sh()
        expected = args.browser_version or upstream.get("version", "")
        problem = fetched_mismatch(args.check_fetched, expected)
        if problem:
            log(problem, level="ERROR")
            return 1
        log(f"fetched build agrees with the suite's engine generation ({major(expected)})")
        pinned_tag = args.pinned_tag if args.pinned_tag is not None else installed_pin_tag()
        if not pinned_tag:
            log("the installed driver pins no browser release; checked the engine generation only")
            return 0
        problem = fetched_tag_mismatch(args.check_fetched, pinned_tag)
        if problem:
            log(problem, level="ERROR")
            return 1
        log(f"fetched build is the pinned release ({pinned_tag})")
        return 0

    if args.check_upstream:
        problem = upstream_mismatch(args.browser_version)
        if problem:
            log(problem, level="ERROR")
            return 1

    resolved = resolve(
        browser_version=args.browser_version, playwright_tag=args.playwright_tag
    )
    if args.json:
        print(json.dumps(resolved, indent=2, sort_keys=True))
    for key, value in resolved.items():
        set_output(key, value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
