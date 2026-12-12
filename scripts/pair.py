#!/usr/bin/env python3
"""Check a paired browser and camoucore pull request, and print the next step of landing them.

A change that spans a launcher here and its browser is two pull requests that
name each other: the browser's ci/driver-ref names this repository's branch,
and python/<launcher>/browser-ref here names the browser's pull request. Each
is then tested on the other's head. RELEASING.md, "A paired change", gives the
order they land in; this reads where a pair stands from GitHub and says what
comes next.

    scripts/pair.py daijro/camoufox#1234 CamouBrowser/camoucore#56
        The pull requests in either order, as owner/repo#number or URLs.
        Checks that each names the other, that both are green and that each
        was tested on the other's head, then prints the next step and the
        commands that do it.

    scripts/pair.py --apply CamouBrowser/camouwolf#12 CamouBrowser/camoucore#56
        Also performs the step, when it is a ref edit, a CI re-run or a merge
        in a CamouBrowser repository. A step in any other repository
        (daijro/camoufox) is only ever printed, for its maintainer. Releases
        are never cut from here.

Needs a GitHub token: GH_TOKEN, or a signed-in `gh`.
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'browser-ci' / 'src'))
from camou_browser_ci import pair  # noqa: E402

# browser-release.py knows each launcher's Official repository, its build
# artifact and its newest release; its name is not an importable one.
_spec = importlib.util.spec_from_file_location('browser_release', ROOT / 'scripts' / 'browser-release.py')
browser_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(browser_release)

if __name__ == '__main__':
    launchers = browser_release.LAUNCHERS
    sys.exit(pair.main(
        ROOT,
        officials={name: browser_release.official_repo(name) for name in launchers},
        artifacts={name: browser_release.BUILDS[name][0] for name in launchers},
        newest_release=lambda name: browser_release.newest_release(name)['tag'],
    ))
