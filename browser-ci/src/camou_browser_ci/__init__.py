"""The browser repositories' shared CI: one copy, for camoufox and camouwolf.

A browser repository's `ci/` keeps only what is its own (building its engine,
its own suites, its release), and runs these through thin `ci/<stage>.py`
entry points. It fetches this package at the camoucore commit its
`ci/browser-ci-ref` names (ci/_bootstrap.py there), so a change here reaches a
browser repository when that repository moves its ref, tested.

`ci/_util.py` there calls `configure()` before importing anything else from
here; see config.py.
"""

from .config import BEST, CHROMIUM, FIREFOX, WORST, Browser, Engine, SuiteSetup, browser, configure

__all__ = ["BEST", "CHROMIUM", "FIREFOX", "WORST", "Browser", "Engine", "SuiteSetup", "browser", "configure"]
