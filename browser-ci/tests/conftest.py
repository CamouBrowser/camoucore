"""Configure camou_browser_ci as a browser repository would, before any test imports it.

`BROWSER_CI_ENGINE` picks the engine (firefox, the default, or chromium), so one
run per engine covers what differs between them; CI runs both. The repository
is tests/repo/, a skeleton of a browser repository's files the stages read.
The duplicate-test policy follows the browser each engine stands for (camoufox
keeps a test's best outcome, camouwolf its worst); a test about the policy
sets it with the `retried` fixture.
"""

import dataclasses
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from camou_browser_ci import BEST, CHROMIUM, FIREFOX, WORST, Browser, SuiteSetup, config, configure  # noqa: E402

ENGINE = {"firefox": FIREFOX, "chromium": CHROMIUM}[os.environ.get("BROWSER_CI_ENGINE", "firefox")]
REPO = HERE / "repo"


def _require_binary(arg):
    # As a repository's hook: `--binary` as given, else the environment's.
    from camou_browser_ci.util import binary_from

    return Path(arg) if arg else binary_from(None)


configure(Browser(
    name="camoutest",
    title="Camoutest",
    engine=ENGINE,
    repo_root=REPO,
    id_salt="camoutest-ci/v1",
    require_binary=_require_binary,
    retried=BEST if ENGINE is FIREFOX else WORST,
    suite=SuiteSetup(tests_dir=REPO / "browser" / "tests" / "playwright"),
    summary_order=("build", "playwright", "sundial"),
    summary_footer="<sub>How the fixture's suites run.</sub>",
))


@pytest.fixture(autouse=True)
def _first_attempt(monkeypatch):
    """Run every test as a first attempt, whatever job runs the suite.

    A re-run job sets GITHUB_RUN_ATTEMPT, which renames saved evidence to
    `<gate>.attemptN.json`; tests that read `<gate>.json` then fail only on
    re-runs. Tests about re-runs set the variable themselves.
    """
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)


@pytest.fixture(autouse=True)
def _work_dir(tmp_path, monkeypatch):
    """Keep every stage's work and results out of the fixture repository."""
    from camou_browser_ci import results, util

    monkeypatch.setattr(util, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(util, "RESULTS_DIR", tmp_path / "work" / "results")
    monkeypatch.setattr(util, "EVIDENCE_DIR", tmp_path / "work" / "results")
    monkeypatch.setattr(results, "EVIDENCE_DIR", tmp_path / "work" / "results")


@pytest.fixture
def retried(monkeypatch):
    """Set the browser's duplicate-test policy (BEST or WORST) for one test."""

    def set_policy(policy):
        monkeypatch.setattr(config, "_BROWSER", dataclasses.replace(config.browser(), retried=policy))

    return set_policy
