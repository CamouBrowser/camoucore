"""The shared stages, tested once for every browser repository.

Moved here with the stages from the browser repositories' ci/tests (camoufox's
and camouwolf's test_ci.py). The pipeline's job is to run the right suite
against the right browser and report honestly; these cover the parts where
"honestly" is load-bearing:

  * nothing identifying a sundial vector may survive redaction, and the public
    output is a grade rather than a breakdown of what is weak;
  * a skip must carry a reason, or it is indistinguishable from hiding a test;
  * sharding must be stable, so a flake does not appear to move between runners;
  * version resolution must never pick a suite newer than the browser, nor one
    above the Playwright ceiling the launcher pins;
  * test identities must survive being run from a different working directory.
"""

from __future__ import annotations

import json
import os
import pathlib
from pathlib import Path
import tempfile
import urllib.error
import urllib.parse

import pytest

from camou_browser_ci import BEST, WORST, results, summarize, versions
from camou_browser_ci.util import BINARY_ENV, binary_from
from camou_browser_ci.junit import junit_test_id, parse_junit
from camou_browser_ci.skiplist import parse_shard, shard_of, skip_reason
from camou_browser_ci.summarize import merge_shards
from camou_browser_ci.sundial import _iter_entries, grade, redact
from camou_browser_ci.util import opaque_id, parse_version, read_upstream_sh
from camou_browser_ci.versions import resolve


SECRETS = [
    "canvas.rasterizer.subpixel-drift",
    "A private vector name nobody may publish",
    "checks whether the FMA3 path is present",
    "return Math.fround(x) !== y",
    "3.14159265358979",
]

FULL_REPORT = {
    "schemaVersion": 1,
    "sundialVersion": "0.3.1",
    "identity": {"name": "Firefox", "os": "linux", "engine": "SpiderMonkey", "tz": "UTC"},
    "summary": {"total": 3, "pass": 1, "fail": 2},
    "failures": {
        "Graphics": [{
            "key": SECRETS[0], "id": "gfx-1", "name": SECRETS[1], "brief": SECRETS[2],
            "src": SECRETS[3], "source": SECRETS[3], "value": SECRETS[4],
            "expect": SECRETS[4], "category": "Graphics", "status": "fail",
        }],
        "Identity": [{
            "key": "identity.nav.oscpu", "id": "id-9", "name": SECRETS[1],
            "value": SECRETS[4], "category": "Identity", "status": "fail",
        }],
    },
    "succeeded": {
        "Identity": [{
            "key": "identity.nav.platform", "id": "id-3", "name": SECRETS[1],
            "value": SECRETS[4], "category": "Identity", "status": "pass",
        }],
    },
    "private": {
        "failures": {
            "Locale": [{
                "key": "pv-secret-vector", "id": "pv-1", "name": SECRETS[1],
                "src": SECRETS[3], "category": "Locale", "status": "fail",
            }],
        },
    },
}

GATED = ["Identity", "Security", "JS Engine", "Display", "Locale", "Network"]
UNGATED = ["Graphics", "Audio", "CPU"]


SKIPS = [
    {"module": "tests/async/test_click.py", "reason": "humanized input"},
    {"test": "tests/async/test_page.py::test_one", "reason": "specific"},
    {"pattern": "[chromium]", "reason": "not a Chromium fork"},
]


PINS = [("v1.62.0", "153.0"), ("v1.61.0", "151.0"), ("v1.60.0", "150.0.2"), ("v1.58.0", "146.0.1")]


@pytest.fixture
def offline_pins(monkeypatch):
    monkeypatch.setattr("camou_browser_ci.versions.pins", lambda below=None: list(PINS))
    monkeypatch.setattr("camou_browser_ci.versions.engine_pinned_by", dict(PINS).get)


SCORE_PAYLOAD = {
    "schemaVersion": 1,
    "mode": "score",
    "sundialVersion": "0.3.1",
    "identity": {"name": "Firefox", "os": "linux"},
    "buckets": {
        # in scope, browser's own behaviour
        "Identity|core": {"scored": 40, "passed": 39, "failed": 1},
        "Network|core": {"scored": 12, "passed": 12, "failed": 0},
        # in scope by category, but reads the host machine
        "Locale|crossOs": {"scored": 18, "passed": 4, "failed": 14},
        # out of scope entirely
        "Graphics|core": {"scored": 9, "passed": 6, "failed": 3},
        "Graphics|crossOs": {"scored": 6, "passed": 1, "failed": 5},
    },
}


def _score_payload(*buckets) -> dict:
    """A minimal sundial score payload: (category, class, scored, passed)."""
    return {
        "schemaVersion": 1,
        "mode": "score",
        "sundialVersion": "0.5.0",
        "buckets": {
            f"{cat}|{cls}": {"scored": n, "passed": p, "failed": n - p}
            for cat, cls, n, p in buckets
        },
    }


def _with_role(monkeypatch, role):
    import camou_browser_ci.sundial as rs

    monkeypatch.setattr(rs, "session_role", lambda *a, **k: role)
    return rs


def _fake_checkout(tmp_path, upstream_modules=("test_page.py",)):
    async_dir = tmp_path / "checkout" / "tests" / "async"
    async_dir.mkdir(parents=True)
    for name in upstream_modules:
        (async_dir / name).write_text("# upstream\n", encoding="utf-8")
    return tmp_path / "checkout"


def _explain_payload():
    return {
        "schemaVersion": 1,
        "mode": "score",
        "sundialVersion": "v0.5.0",
        "buckets": {
            "Identity|core": {"scored": 10, "passed": 8},
            "Graphics|core": {"scored": 4, "passed": 3},
            "Identity|crossOs": {"scored": 5, "passed": 4},
        },
    }


def _stub_sundial(monkeypatch, rs, payload):
    monkeypatch.setattr(rs, "_config", lambda: {
        "enabled": True,
        "url": "https://sundial.invalid",
        "gated_categories": ["Identity"],
        "ungated_categories": ["Graphics"],
        "min_pass_rate": 0.5,
    })
    monkeypatch.setattr(rs, "authenticate", lambda *a, **k: "cookie")
    monkeypatch.setattr(rs, "assert_role_cannot_read_vectors", lambda *a, **k: "guest")

    async def _scan(**_kwargs):
        return payload

    monkeypatch.setattr(rs, "scan", _scan)
    monkeypatch.setattr(rs, "seal", lambda *a, **k: None)
    monkeypatch.setenv("SUNDIAL_AUTOMATION_KEY", "a-key")


def _write_result(directory, gate, status, **extra):
    payload = {"gate": gate, "status": status, "tests": {}, "metrics": {}, "notes": []}
    payload.update(extra)
    (directory / f"{gate}.json").write_text(json.dumps(payload), encoding="utf-8")



def test_redaction_leaks_nothing_identifying():
    blob = json.dumps(redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False))
    for secret in SECRETS:
        assert secret not in blob, f"redaction leaked: {secret!r}"
    for key in ("canvas.rasterizer.subpixel-drift", "identity.nav.oscpu", "pv-secret-vector"):
        assert key not in blob, f"redaction leaked the vector key {key!r}"


def test_only_whitelisted_keys_are_published():
    """A whitelist, not a blacklist.

    A blacklist only stops the leaks somebody already thought of: add a field to
    redact() and forget to consider it, and a blacklist ships it. This fails.
    """
    from camou_browser_ci.sundial import _PUBLISHABLE

    out = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    assert set(out) <= _PUBLISHABLE, f"published beyond the whitelist: {set(out) - _PUBLISHABLE}"
    assert set(out) == {
        "grade", "checks_total", "checks_passed", "pass_rate",
        "out_of_scope_failed", "unknown_category_checks",
        "cross_os_total", "cross_os_passed",
        "score_mode", "os", "sundial_version", "schema_version",
    }


def test_publishing_an_unlisted_key_is_refused():
    """The whitelist has to actually bite, not just describe intent."""
    from camou_browser_ci.sundial import _assert_publishable

    with pytest.raises(RuntimeError, match="whitelist"):
        _assert_publishable({"grade": "A", "by_category": {"Graphics": 3}})


def test_no_per_vector_rows_survive():
    """Not even opaque ones.

    An HMAC names nothing, but a map of them says how many distinct checks fail
    and lets a reader follow the same id across releases. The instruction was a
    score, so there are no rows at all.
    """
    out = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    assert "tests" not in out and "ungated_tests" not in out
    for value in out.values():
        assert not isinstance(value, dict), f"a mapping survived redaction: {value!r}"
    # And nothing that looks like an opaque id.
    blob = json.dumps(out)
    for key in ("canvas.rasterizer.subpixel-drift", "identity.nav.oscpu", "pv-secret-vector"):
        assert opaque_id(key) not in blob


def test_no_category_names_are_published():
    """A table reading "Graphics 3/17" is the most useful single fact an
    adversary could take from a public CI log."""
    blob = json.dumps(redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False))
    for category in GATED + UNGATED:
        assert category not in blob, f"published output names the category {category!r}"


def test_only_in_scope_checks_are_scored():
    out = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    # Identity: one pass, one fail. Locale (private): one fail. -> 1/3 in scope.
    assert out["checks_total"] == 3
    assert out["checks_passed"] == 1
    assert out["pass_rate"] == pytest.approx(1 / 3, abs=1e-4)
    # Graphics is out of scope: counted, never scored.
    assert out["out_of_scope_failed"] == 1


@pytest.mark.parametrize(
    "rate,expected",
    [(1.0, "A+"), (0.99, "A+"), (0.975, "A"), (0.95, "B"), (0.91, "C"), (0.85, "D"), (0.5, "F")],
)
def test_grade_boundaries(rate, expected):
    assert grade(rate) == expected


def test_iter_entries_finds_public_and_private():
    keys = {k for k, _, _ in _iter_entries(FULL_REPORT)}
    assert "pv-secret-vector" in keys
    assert "identity.nav.platform" in keys


@pytest.mark.parametrize(
    "classname,name,expected",
    [
        ("tests.async.test_page", "test_foo", "async/test_page.py::test_foo"),
        ("async.test_page", "test_foo", "async/test_page.py::test_foo"),
        # A test inside a class: the trailing segment is the class, not a
        # module, so it has to stay on the far side of the `.py`.
        (
            "async.test_page_clock.TestWhileRunning",
            "test_should_pause",
            "async/test_page_clock.py::TestWhileRunning::test_should_pause",
        ),
        (
            "tests.async.test_page_clock.TestWhileRunning",
            "test_should_pause",
            "async/test_page_clock.py::TestWhileRunning::test_should_pause",
        ),
        # Nested classes keep their order.
        (
            "async.test_x.TestOuter.TestInner",
            "test_y",
            "async/test_x.py::TestOuter::TestInner::test_y",
        ),
        # Nothing that looks like a test module: fall back to the old shape
        # rather than inventing one.
        ("some.module", "test_z", "some/module.py::test_z"),
    ],
)
def test_junit_ids_are_stable_across_rootdirs(classname, name, expected):
    """How many leading segments junit reports depends on where pytest ran."""
    assert junit_test_id(classname, name) == expected


def test_a_class_based_id_is_a_node_id_pytest_would_accept():
    """The id is fed back to pytest and matched against ci/skiplist.yml.

    Both uses need a real node id: `path/to/file.py::Class::test`. The bug this
    guards against turned the class into a directory
    (`test_page_clock/TestWhileRunning.py::test_should_pause`), which named no
    file on disk, so `--last-failed` could not re-run it and no skiplist entry
    could match it.
    """
    tid = junit_test_id("async.test_page_clock.TestWhileRunning", "test_should_pause")
    path, _, rest = tid.partition("::")
    assert path.endswith(".py")
    assert "TestWhileRunning" not in path, "the class must not become part of the path"
    assert rest == "TestWhileRunning::test_should_pause"


def test_version_parsing():
    assert parse_version("153.0.4") == (153, 0, 4)
    assert parse_version("155.0") == (155, 0, 0)


def test_upstream_sh_parsing_skips_comments(tmp_path):
    path = tmp_path / "upstream.sh"
    path.write_text("# a comment\nversion=152.0.4\nrelease='beta.31'\n")
    assert read_upstream_sh(path) == {"version": "152.0.4", "release": "beta.31"}


def test_gate_result_keeps_the_best_outcome_across_retries(retried):
    retried(BEST)
    result = results.GateResult(gate="x")
    result.record("t", "fail")
    result.record("t", "pass")
    result.record("t", "fail")
    assert result.tests["t"] == "pass"


def test_a_rerun_job_result_replaces_the_first_attempts(tmp_path, monkeypatch):
    """"Rerun failed jobs" must be able to turn the summary green.

    Every attempt's `results-*` artifacts stay in the run, and the summary
    merges them all into one directory. When both attempts wrote
    native_browser.json, one overwrote the other in no particular order: run
    36266928260's rerun passed, and the summary still reported attempt 1's
    failure. A rerun's result must land beside the first and win.
    """
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    results.GateResult(gate="native_browser").finish(results.FAIL).save(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    results.GateResult(gate="native_browser").finish(results.PASS).save(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    results.GateResult(gate="patch_guards").finish(results.PASS).save(tmp_path)

    assert len(list(tmp_path.glob("native_browser*.json"))) == 2
    merged = results.load_all(tmp_path)
    assert merged["native_browser"]["status"] == results.PASS
    assert merged["patch_guards"]["status"] == results.PASS
    assert results.load("native_browser", tmp_path)["status"] == results.PASS


def test_a_later_attempt_wins_whatever_order_the_files_sort_in(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "10")
    results.GateResult(gate="g").finish(results.PASS).save(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "9")
    results.GateResult(gate="g").finish(results.FAIL).save(tmp_path)
    assert results.load_all(tmp_path)["g"]["status"] == results.PASS


@pytest.mark.parametrize(
    "nodeid,expected",
    [
        ("tests/async/test_click.py::test_anything", "humanized input"),
        ("tests/async/test_clicker.py::test_anything", None),   # prefix must not over-match
        ("tests/async/test_page.py::test_one", "specific"),
        ("tests/async/test_page.py::test_two", None),
        ("tests/async/test_x.py::test_y[chromium]", "not a Chromium fork"),
        ("tests/async/test_x.py::test_y[firefox]", None),
        # Every test in the suite is parameterised by browser, so this is the
        # only spelling a `test:` entry ever actually meets.
        ("tests/async/test_page.py::test_one[firefox]", "specific"),
        ("tests/async/test_page.py::test_two[firefox]", None),
        # Stripping the parameters must not widen the match to a longer name.
        ("tests/async/test_page.py::test_one_more[firefox]", None),
    ],
)
def test_skip_matching(nodeid, expected):
    assert skip_reason(nodeid, SKIPS) == expected


def test_shards_partition_the_suite_exactly_once():
    nodeids = [f"tests/async/test_{i // 20}.py::test_{i}" for i in range(600)]
    seen = {}
    for shard in range(1, 7):
        for nodeid in nodeids:
            if shard_of(nodeid, 6) == shard:
                assert nodeid not in seen, f"{nodeid} landed in two shards"
                seen[nodeid] = shard
    assert len(seen) == len(nodeids), "some tests landed in no shard"


def test_shards_are_roughly_even():
    nodeids = [f"tests/async/test_{i // 20}.py::test_{i}" for i in range(1500)]
    counts = [sum(1 for n in nodeids if shard_of(n, 6) == s) for s in range(1, 7)]
    assert min(counts) > len(nodeids) / 6 * 0.8, counts


def test_shard_membership_is_stable_when_a_test_is_inserted():
    """Hashed, not positional: adding a test in the middle of a file must not
    reshuffle every later test, or a flake looks like it moved runners."""
    before = {n: shard_of(n, 6) for n in ("a::t1", "a::t2", "a::t3")}
    after = {n: shard_of(n, 6) for n in ("a::t1", "a::t_new", "a::t2", "a::t3")}
    for nodeid, shard in before.items():
        assert after[nodeid] == shard


@pytest.mark.parametrize("raw,expected", [("3/6", (3, 6)), ("1/1", (1, 1)), (None, None), ("", None)])
def test_parse_shard(raw, expected):
    assert parse_shard(raw) == expected


@pytest.mark.parametrize("raw", ["0/6", "7/6", "abc", "3/0"])
def test_parse_shard_rejects_nonsense(raw):
    with pytest.raises(RuntimeError):
        parse_shard(raw)


def test_never_picks_a_suite_newer_than_the_browser(offline_pins, monkeypatch):
    """A newer suite assumes engine work this build does not have, so every
    failure it reports would be ambiguous."""
    monkeypatch.setattr("camou_browser_ci.versions.read_upstream_sh", lambda: {"version": "152.0.4", "release": "beta.31"})
    out = resolve()
    assert out["playwright_tag"] == "v1.61.0"
    assert parse_version(out[versions.PINNED_KEY]) <= parse_version("152.0.4")


def test_the_harness_can_pass_a_version_in(offline_pins, monkeypatch):
    monkeypatch.setattr("camou_browser_ci.versions.read_upstream_sh", lambda: {"version": "152.0.4", "release": "beta.31"})
    assert resolve(browser_version="153.0.4")["playwright_tag"] == "v1.62.0"
    assert resolve(browser_version="146.0.1")["playwright_tag"] == "v1.58.0"


def test_an_explicit_tag_wins(offline_pins, monkeypatch):
    monkeypatch.setattr("camou_browser_ci.versions.read_upstream_sh", lambda: {"version": "146.0.1", "release": "beta.1"})
    out = resolve(playwright_tag="v1.62.0")
    assert out["playwright_tag"] == "v1.62.0"


def test_a_browser_older_than_every_suite_still_resolves(offline_pins, monkeypatch):
    """An old branch should still get tested, loudly, rather than not at all."""
    monkeypatch.setattr("camou_browser_ci.versions.read_upstream_sh", lambda: {"version": "120.0", "release": "old"})
    out = resolve()
    assert out["playwright_tag"] == "v1.58.0"
    assert "oldest available" in out["note"]


def test_shards_merge_into_one_record():
    records = {
        "playwright_upstream-1of3": {
            "gate": "playwright_upstream-1of3", "status": "pass",
            "tests": {"a::t1": "pass"}, "metrics": {"shard": "1/3"}, "notes": ["ok"],
        },
        "playwright_upstream-2of3": {
            "gate": "playwright_upstream-2of3", "status": "fail",
            "tests": {"a::t2": "fail"}, "metrics": {"shard": "2/3"}, "notes": ["one failed"],
        },
        "playwright_upstream-3of3": {
            "gate": "playwright_upstream-3of3", "status": "pass",
            "tests": {"a::t3": "pass"}, "metrics": {"shard": "3/3"}, "notes": ["ok"],
        },
        "build": {"gate": "build", "status": "pass", "tests": {}, "metrics": {}, "notes": []},
    }
    merged = merge_shards(records)
    assert set(merged) == {"playwright_upstream", "build"}
    combined = merged["playwright_upstream"]
    assert combined["tests"] == {"a::t1": "pass", "a::t2": "fail", "a::t3": "pass"}
    assert combined["status"] == "fail", "one failing shard must fail the suite"
    assert combined["metrics"]["shards"] == 3
    assert combined["metrics"]["tally"]["total"] == 3
    assert "shard" not in combined["metrics"]


def test_an_errored_shard_beats_a_failed_one():
    records = {
        "s-1of2": {"gate": "s-1of2", "status": "fail", "tests": {"a::1": "fail"}, "metrics": {}, "notes": []},
        "s-2of2": {"gate": "s-2of2", "status": "error", "tests": {}, "metrics": {}, "notes": []},
    }
    assert merge_shards(records)["s"]["status"] == "error"


def test_cross_os_failures_never_count_against_the_score():
    """A browser claiming macOS on Linux fails the host-OS detectors regardless.

    Those read the machine underneath, not the disguise, and Camoufox does not
    claim byte-identical cross-OS emulation -- so counting them would mark it
    down for a promise nobody made.
    """
    out = redact(SCORE_PAYLOAD, GATED, UNGATED, os_name="linux")
    # Identity + Network core only: 52 scored, 51 passed.
    assert out["checks_total"] == 52
    assert out["checks_passed"] == 51
    assert out["pass_rate"] == pytest.approx(51 / 52, abs=1e-4)
    # The 14 Locale cross-OS failures did not drag it down...
    assert out["grade"] == "A"
    # ...but they are still reported, from both categories.
    assert out["cross_os_total"] == 24
    assert out["cross_os_passed"] == 5


def test_out_of_scope_failures_are_counted_but_not_scored():
    out = redact(SCORE_PAYLOAD, GATED, UNGATED, os_name="linux")
    # Graphics is not a gated category: its 3 core failures are counted only.
    assert out["out_of_scope_failed"] == 3


def test_the_score_payload_publishes_no_categories_or_classes():
    """Checked against keys and values, not the raw JSON text.

    A substring scan flagged "score_mode" for containing "core", which is the
    kind of false positive that gets an assertion loosened until it stops
    catching anything.
    """
    out = redact(SCORE_PAYLOAD, GATED, UNGATED, os_name="linux")
    forbidden = {"Identity", "Network", "Locale", "Graphics", "crossOs", "core", "buckets"}

    assert not (set(out) & forbidden), f"a published key names a category or class: {set(out) & forbidden}"
    leaked = [v for v in out.values() if isinstance(v, str) and v in forbidden]
    assert not leaked, f"a published value names a category or class: {leaked}"
    # And no nested structure that could carry one.
    assert all(not isinstance(v, (dict, list)) for v in out.values())


def test_a_full_report_still_folds_to_the_same_shape():
    """Older sundial, or a deliberate local run, must not break the gate."""
    from camou_browser_ci.sundial import _PUBLISHABLE

    out = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    assert set(out) <= _PUBLISHABLE
    assert out["checks_total"] == 3 and out["checks_passed"] == 1
    # A full report carries no class tags, so nothing is attributed to cross-OS.
    assert out["cross_os_total"] == 0


def test_a_deployment_without_score_mode_is_flagged_not_silent():
    """An old sundial ignores ?score=1 and posts the whole report.

    The numbers still come out right, but nothing is classified, so every
    cross-OS tally reads zero -- which looks like "no host-OS failures" rather
    than "nobody sorted them". score_mode says which of those it is.
    """
    assert redact(SCORE_PAYLOAD, GATED, UNGATED, os_name="linux")["score_mode"] is True
    legacy = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    assert legacy["score_mode"] is False
    assert legacy["cross_os_total"] == 0


def test_run_pytest_clears_a_previous_runs_junit(tmp_path, monkeypatch):
    """pytest that dies before writing junit must leave no results to parse."""
    from camou_browser_ci import junit as _pytest
    from camou_browser_ci.util import Result

    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuite><testcase classname="t" name="old"/></testsuite>')
    monkeypatch.setattr(_pytest, "run", lambda cmd, **kw: Result(4, "", ""))
    _pytest.run_pytest(cwd=tmp_path, python=pathlib.Path("python"), args=[], junit=junit,
                       per_test_timeout=None)
    assert _pytest.parse_junit(junit) == {}


@pytest.fixture
def playwright_site(monkeypatch):
    """GitHub, with a list of (tag, engine version or the error its fetch gives)."""
    import io
    import urllib.error
    import urllib.request

    def serve(releases, ceiling=(1, 63, 0)):
        asked = []

        def urlopen(request, timeout=None):
            url = request.full_url
            asked.append(url)
            if "/tags?" in url:
                body = [{"name": tag} for tag, _ in releases]
            else:
                answer = next(a for tag, a in releases if f"/{tag}/" in url)
                if isinstance(answer, int):
                    raise urllib.error.HTTPError(url, answer, "refused", {}, None)
                if isinstance(answer, Exception):
                    raise answer
                body = {"browsers": [{"name": versions.ENGINE.name, "browserVersion": answer}]}
            return io.BytesIO(json.dumps(body).encode())

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setattr("camou_browser_ci.util.time.sleep", lambda seconds: None)
        monkeypatch.setattr(versions, "client_ceiling", lambda: ceiling)
        return asked

    return serve


def test_version_resolution_honours_the_drivers_playwright_ceiling(playwright_site):
    """The resolver must not pick a client the driver refuses to install.

    `camoufox.server` imports `playwright._impl._driver`, a private API, so
    the driver pins a ceiling. Above it, whatever Juggler changed in between is
    reported as a browser failure in a suite nobody shipping the package could
    reproduce.
    """
    playwright_site([("v1.64.0", "158.0"), ("v1.63.0", "156.0"), ("v1.62.0", "153.0")])
    assert resolve(browser_version="158.0.1")["playwright_tag"] == "v1.62.0"


def test_newer_playwright_releases_do_not_push_the_allowed_suite_out(playwright_site):
    playwright_site([(f"v1.{minor}.0", "158.0") for minor in range(80, 62, -1)] + [("v1.62.0", "153.0")])
    assert resolve(browser_version="158.0.1")["playwright_tag"] == "v1.62.0"


def test_no_suite_under_the_ceiling_stops_the_run(playwright_site):
    playwright_site([("v1.64.0", "158.0"), ("v1.63.0", "156.0")])
    with pytest.raises(SystemExit, match="1.63.0"):
        resolve(browser_version="158.0.1")


@pytest.mark.parametrize("failure", [503, 429, 403, ConnectionResetError("reset"), TimeoutError("timed out")])
def test_a_failed_fetch_stops_the_run_and_does_not_change_the_suite(playwright_site, failure):
    """Read as "this tag names no such browser", it left the right suite out of the list."""
    asked = playwright_site([("v1.62.0", failure), ("v1.61.0", "151.0"), ("v1.60.0", "150.0")])
    with pytest.raises(OSError):
        resolve(browser_version="158.0.1")
    # Refused for good is not asked again.
    assert sum("/v1.62.0/" in url for url in asked) == (1 if failure == 403 else 5)


def test_a_fetch_that_recovers_is_used(playwright_site, monkeypatch):
    import urllib.request

    playwright_site([("v1.62.0", "153.0"), ("v1.61.0", "151.0")])
    served, failures = urllib.request.urlopen, [ConnectionResetError("reset"), TimeoutError("timed out")]

    def urlopen(request, timeout=None):
        if "/v1.62.0/" in request.full_url and failures:
            raise failures.pop()
        return served(request, timeout)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert resolve(browser_version="158.0.1")["playwright_tag"] == "v1.62.0"
    assert not failures


def test_a_release_without_browsers_json_is_left_out(playwright_site):
    playwright_site([("v1.62.1", 404), ("v1.62.0", "153.0")])
    assert resolve(browser_version="158.0.1")["playwright_tag"] == "v1.62.0"


def test_the_built_in_table_obeys_the_ceiling_too(playwright_site, monkeypatch):
    playwright_site([], ceiling=(1, 62, 0))

    def unreachable():
        raise OSError("no network")

    monkeypatch.setattr(versions, "released_tags", unreachable)
    assert resolve(browser_version="158.0.1")["playwright_tag"] == "v1.61.0"


@pytest.mark.parametrize("peers, ceiling", [
    ({"playwright-core": "<1.63"}, (1, 63, 0)),
    ({"playwright-core": "< 1.62.1"}, (1, 62, 1)),
    # Only a bare ceiling is one: a range would need reading as a range.
    ({"playwright-core": ">=1.50 <1.63"}, None),
    ({"playwright-core": "*"}, None),
    ({}, None),
])
def test_the_ceiling_is_read_from_the_wrappers_peer_range(peers, ceiling, tmp_path, monkeypatch):
    from camou_browser_ci import versions

    (tmp_path / "npm").mkdir()
    (tmp_path / "npm" / "package.json").write_text(json.dumps({"peerDependencies": peers}))
    monkeypatch.setattr(versions, "REPO_ROOT", tmp_path)
    assert versions.client_ceiling() == ceiling


def test_no_wrapper_package_means_no_ceiling(tmp_path, monkeypatch):
    from camou_browser_ci import versions

    monkeypatch.setattr(versions, "REPO_ROOT", tmp_path)
    assert versions.client_ceiling() is None


def test_a_full_report_is_refused_by_default():
    """The gate only ever asks for `?auto=1&score=1`.

    So a full report arriving here means the deployment did not honour it. That
    is the one case where the vectors really are in this process, and folding
    them down anyway would mean they passed through and nobody noticed -- the
    failure has to be loud.
    """
    with pytest.raises(RuntimeError, match="full report, not a score"):
        redact(FULL_REPORT, GATED, UNGATED, os_name="linux")


def test_a_full_report_still_folds_when_explicitly_allowed():
    """The escape hatch is for a local run under an account allowed a report."""
    out = redact(FULL_REPORT, GATED, UNGATED, os_name="linux", require_score_mode=False)
    assert out["score_mode"] is False
    assert out["checks_total"] > 0


def test_the_score_payload_is_accepted_without_the_flag():
    assert redact(SCORE_PAYLOAD, GATED, UNGATED, os_name="linux")["score_mode"] is True


def test_the_gate_is_off_unless_the_config_says_otherwise():
    """Absent the key, off.

    The check talks to a private suite and puts the answer in a public log, so
    the safe default is not to run. A config predating the flag must not start
    running by inheriting a permissive default.
    """
    from camou_browser_ci.sundial import is_enabled

    assert is_enabled({}) is False
    assert is_enabled({"url": "https://example.invalid"}) is False
    assert is_enabled({"enabled": False}) is False
    assert is_enabled({"enabled": True}) is True


def test_a_disabled_gate_makes_no_request():
    """Disabled means no credential is read and no connection is opened.

    Asserted by making every route out fatal: authenticate(), both of the login
    functions it can reach, and scan() all raise if called, and the credential is
    put in the environment so that a gate which ignored the flag would sail past
    the missing-credential check and hit them.
    """
    import camou_browser_ci.sundial as rs

    calls = []

    def explode(*args, **kwargs):
        calls.append(args)
        raise AssertionError("a disabled stealth gate contacted sundial")

    names = ("authenticate", "login", "login_with_key", "scan")
    monkey = {name: getattr(rs, name) for name in names}
    monkey["_config"] = rs._config
    for name in names:
        setattr(rs, name, explode)
    rs._config = lambda: {"enabled": False, "url": "https://sundial.invalid"}
    old_key = os.environ.get("SUNDIAL_AUTOMATION_KEY")
    os.environ["SUNDIAL_AUTOMATION_KEY"] = "would-be-used-if-the-flag-were-ignored"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            code = rs.gate(["--binary", "/nonexistent", "--evidence-dir", tmp])
            produced = pathlib.Path(tmp) / "sundial.json"
            written = json.loads(produced.read_text()) if produced.exists() else None
    finally:
        for name in names:
            setattr(rs, name, monkey[name])
        rs._config = monkey["_config"]
        if old_key is None:
            os.environ.pop("SUNDIAL_AUTOMATION_KEY", None)
        else:
            os.environ["SUNDIAL_AUTOMATION_KEY"] = old_key

    assert calls == [], "the gate reached the network while disabled"
    assert code == 0, "a disabled gate is a skip, not a failure"
    # No result file, matching CI, where the job is never scheduled. A skip
    # record here would fail a summary that CI would have passed.
    assert written is None, "a disabled gate must not write a result file"


def test_a_category_in_neither_list_is_counted_as_unknown():
    out = redact(
        _score_payload(
            ("Identity", "core", 10, 10),
            ("Graphics", "core", 5, 3),      # deliberately ungated
            ("Battery", "core", 4, 1),       # a section nobody has ruled on
        ),
        GATED, UNGATED, os_name="linux",
    )
    assert out["checks_total"] == 10
    assert out["unknown_category_checks"] == 4
    # Still only a count -- the category name never reaches the metrics.
    assert "Battery" not in json.dumps(out)


def test_a_known_ungated_category_is_not_unknown():
    out = redact(
        _score_payload(("Identity", "core", 10, 10), ("Graphics", "core", 5, 3)),
        GATED, UNGATED, os_name="linux",
    )
    assert out["unknown_category_checks"] == 0
    assert out["out_of_scope_failed"] == 2


def test_a_teed_run_keeps_stdout_and_stderr():
    """run_prepare's classifier reads this output, so losing stderr loses the diagnosis."""
    from camou_browser_ci.util import run

    proc = run(["bash", "-c", "echo on-stdout; echo on-stderr >&2; exit 3"], timeout=30, tee=True)
    assert proc.code == 3
    assert "on-stdout" in proc.combined() and "on-stderr" in proc.combined()


def test_a_step_that_wedges_without_printing_is_killed():
    """The timeout has to cover a silent hang, which is what a stalled download is.

    Draining the pipe on the calling thread would block in readline until EOF
    and only then reach proc.wait(timeout=...) -- so a process producing no
    output would never be timed out at all.
    """
    import time

    from camou_browser_ci.util import run

    started = time.monotonic()
    proc = run(["bash", "-c", "sleep 60"], timeout=2, tee=True)
    elapsed = time.monotonic() - started
    assert proc.code == 124, "a timed-out step must not report success"
    assert "TIMEOUT" in proc.combined()
    assert elapsed < 15, f"the timeout did not fire promptly ({elapsed:.1f}s)"


def test_a_child_holding_the_output_open_does_not_outlast_the_timeout():
    """The command exits, but a child it left running keeps the pipe open."""
    import time

    from camou_browser_ci.util import run

    started = time.monotonic()
    proc = run(["bash", "-c", "sleep 60 & echo started"], timeout=2, tee=True)
    elapsed = time.monotonic() - started
    assert proc.code == 124
    assert "started" in proc.stdout
    assert elapsed < 15, f"the timeout did not fire promptly ({elapsed:.1f}s)"


def test_scrub_removes_the_secret_in_both_encodings():
    """An exception from urllib can carry the URL that raised it.

    For the token route that URL *is* the credential, percent-encoded. Whatever
    reaches result.note() is published to the results artifact and the pull
    request comment, so it goes through scrub() first.
    """
    from camou_browser_ci.sundial import scrub

    secret = "yPsM+key/with=specials"
    quoted = urllib.parse.quote(secret, safe="")
    text = f"HTTPError at https://sundial.daijro.dev/automated?key={quoted} and raw {secret}"
    out = scrub(text, secret)
    assert secret not in out
    assert quoted not in out
    assert out.count("<redacted>") == 2


def test_scrub_is_a_no_op_without_a_secret():
    from camou_browser_ci.sundial import scrub

    assert scrub("nothing to hide", "") == "nothing to hide"


def test_a_failed_login_never_publishes_the_credential():
    """End to end: a bad credential fails the gate without leaking itself."""
    import camou_browser_ci.sundial as rs

    secret = "super-secret-automation-key"

    def boom(base_url, key, **kwargs):
        raise urllib.error.HTTPError(
            f"{base_url}/automated?key={urllib.parse.quote(secret, safe='')}",
            401, "Unauthorized", {}, None,
        )

    monkey = {"login_with_key": rs.login_with_key, "login": rs.login}
    rs.login_with_key = boom
    rs.login = lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"rejected {secret}"))
    try:
        with pytest.raises(RuntimeError) as exc_info:
            rs.authenticate("https://sundial.invalid", "guest", secret)
    finally:
        rs.login_with_key, rs.login = monkey["login_with_key"], monkey["login"]

    message = str(exc_info.value)
    assert secret not in message, "the credential reached the published error text"
    assert "<redacted>" in message
    # Still says enough to act on.
    assert "automation key" in message and "form login" in message


@pytest.mark.parametrize("role", ["guest", "ci"])
def test_a_role_without_the_vectors_is_accepted(monkeypatch, role):
    rs = _with_role(monkeypatch, role)
    assert rs.assert_role_cannot_read_vectors("https://sundial.invalid", "cookie") == role


@pytest.mark.parametrize("role", ["private", "admin"])
def test_a_role_that_can_read_the_vectors_is_refused(monkeypatch, role):
    """`/automated?key=` resolves to `private` when handed the private key.

    The two keys look identical, so "we set the guest one" is an assumption
    until something checks. Loading the vectors onto a public runner is the
    exact outcome this gate exists to prevent, so the check has to come before
    the browser opens sundial -- not after, and not in redaction, which only
    governs what gets published.
    """
    rs = _with_role(monkeypatch, role)
    with pytest.raises(RuntimeError, match=f"{role}.*role"):
        rs.assert_role_cannot_read_vectors("https://sundial.invalid", "cookie")


def test_an_unreadable_role_fails_closed(monkeypatch):
    """Not knowing the role is not the same as the role being safe."""
    rs = _with_role(monkeypatch, None)
    with pytest.raises(RuntimeError, match="did not say what role"):
        rs.assert_role_cannot_read_vectors("https://sundial.invalid", "cookie")


def test_the_role_is_publishable_but_the_whitelist_still_bites():
    from camou_browser_ci.sundial import _PUBLISHABLE, _assert_publishable

    assert "sundial_role" in _PUBLISHABLE
    _assert_publishable({"sundial_role": "guest"})
    with pytest.raises(RuntimeError):
        _assert_publishable({"sundial_role": "guest", "vector_name": "pv-secret"})


def test_the_evidence_records_which_role_the_run_used(monkeypatch, tmp_path):
    """`sundial_role` has to survive into the saved result, not just be checked.

    redact()'s output replaces result.metrics wholesale, so a role recorded
    before the scan was silently dropped on the way out -- the check still ran
    and still failed closed, but the artifact did not say which role it had
    confirmed, leaving "the vectors were never served to this session"
    unverifiable after the fact.
    """
    import camou_browser_ci.sundial as rs

    score = {
        "schemaVersion": 1,
        "mode": "score",
        "sundialVersion": "v0.5.0",
        "buckets": {"Identity|core": {"scored": 10, "passed": 10, "failed": 0}},
    }

    monkeypatch.setattr(rs, "_config", lambda: {
        "enabled": True,
        "url": "https://sundial.invalid",
        "gated_categories": ["Identity"],
        "ungated_categories": ["Graphics"],
        "min_pass_rate": 0.9,
    })
    monkeypatch.setattr(rs, "authenticate", lambda *a, **k: "cookie")
    monkeypatch.setattr(rs, "assert_role_cannot_read_vectors", lambda *a, **k: "guest")
    async def _scan(**_kwargs):
        return score

    monkeypatch.setattr(rs, "scan", _scan)
    monkeypatch.setattr(rs, "seal", lambda *a, **k: None)
    monkeypatch.setenv("SUNDIAL_AUTOMATION_KEY", "a-key")

    code = rs.gate(["--binary", str(tmp_path / "fake-bin"), "--evidence-dir", str(tmp_path)])
    saved = json.loads((tmp_path / "sundial.json").read_text())

    assert code == 0, saved.get("notes")
    assert saved["metrics"]["sundial_role"] == "guest"
    # And it is still only ever counts beside it.
    assert "vector" not in json.dumps(saved).lower()


def test_the_overlay_refuses_to_shadow_an_upstream_module(tmp_path, monkeypatch):
    """Copying over an upstream file would drop every test in it, silently.

    The suite would simply be smaller, with nothing in the log to say a module
    had been replaced -- so this has to be refused rather than resolved.
    """
    from camou_browser_ci import suite

    checkout = _fake_checkout(tmp_path, upstream_modules=("test_page.py",))
    ours = tmp_path / "camoufox"
    ours.mkdir()
    (ours / "test_page.py").write_text("# ours\n", encoding="utf-8")
    monkeypatch.setattr(suite, "OWN_TESTS", ours)

    with pytest.raises(SystemExit):
        suite.overlay(checkout)

    assert (checkout / "tests" / "async" / "test_page.py").read_text() == "# upstream\n"


def test_the_overlay_is_idempotent_and_clears_stale_files(tmp_path, monkeypatch):
    """A reused checkout must not trip the collision check on our own files.

    `fetch()` reuses a checkout when one is already there, so the second run
    finds the first run's copies already in place. It must overwrite those --
    and drop a module we have since renamed, which would otherwise linger and
    keep passing against code that no longer claims it.
    """
    from camou_browser_ci import suite

    checkout = _fake_checkout(tmp_path)
    ours = tmp_path / "camoufox"
    ours.mkdir()
    (ours / "test_ours.py").write_text("# v1\n", encoding="utf-8")
    monkeypatch.setattr(suite, "OWN_TESTS", ours)

    assert suite.overlay(checkout) == ["test_ours.py"]

    # Second run: same file, edited, plus one renamed away.
    (ours / "test_ours.py").write_text("# v2\n", encoding="utf-8")
    assert suite.overlay(checkout) == ["test_ours.py"]
    assert (checkout / "tests" / "async" / "test_ours.py").read_text() == "# v2\n"

    (ours / "test_ours.py").rename(ours / "test_renamed.py")
    assert suite.overlay(checkout) == ["test_renamed.py"]
    assert not (checkout / "tests" / "async" / "test_ours.py").exists()
    assert (checkout / "tests" / "async" / "test_renamed.py").exists()
    # Upstream's own module is untouched throughout.
    assert (checkout / "tests" / "async" / "test_page.py").read_text() == "# upstream\n"


def test_explain_is_refused_in_ci(monkeypatch, tmp_path):
    """A per-category weakness map must not be written to a public workflow log.

    The counts are not vectors, but they do say where this browser is weak, and
    the repository is public. Refused before anything is sent, so the flag cannot
    be switched on in CI and discovered afterwards.
    """
    import camou_browser_ci.sundial as rs

    _stub_sundial(monkeypatch, rs, _explain_payload())
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    with pytest.raises(SystemExit, match="public"):
        rs.gate(["--explain", "--binary", str(tmp_path / "bin"), "--evidence-dir", str(tmp_path)])

    assert not (tmp_path / "sundial.json").exists(), "refused before anything ran"


def test_explain_prints_but_never_records(monkeypatch, tmp_path, capsys):
    """The breakdown goes to the terminal; the artifact keeps only the whitelist.

    This is the boundary the whole module is built around, so assert it on the
    one path that deliberately produces more detail than it publishes.
    """
    import camou_browser_ci.sundial as rs

    _stub_sundial(monkeypatch, rs, _explain_payload())
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    code = rs.gate(["--explain", "--binary", str(tmp_path / "bin"), "--evidence-dir", str(tmp_path)])
    printed = capsys.readouterr().out
    saved = json.loads((tmp_path / "sundial.json").read_text())

    assert code == 0, saved.get("notes")
    assert "per-category breakdown" in printed and "Identity" in printed
    # Nothing about categories reached the artifact.
    assert "Identity" not in json.dumps(saved)
    assert "breakdown" not in json.dumps(saved)
    assert set(saved["metrics"]) <= set(rs._PUBLISHABLE)


def test_explain_says_the_names_are_not_available(monkeypatch):
    """The output must not imply it is showing individual checks.

    Score mode carries no check names at all, so a reader who takes this for the
    full answer would conclude the failing checks are unknowable rather than
    that they need a different credential.
    """
    from camou_browser_ci.sundial import explain_buckets

    lines = "\n".join(explain_buckets(_explain_payload(), ["Identity"], ["Graphics"]))
    assert "--allow-full-report" in lines
    assert "no check names" in lines


def test_explain_flags_a_category_nobody_has_classified():
    """Same rule as the gate: a new sundial section must not default to ignored."""
    from camou_browser_ci.sundial import explain_buckets

    payload = {"mode": "score", "buckets": {"Quantum|core": {"scored": 3, "passed": 1}}}
    lines = "\n".join(explain_buckets(payload, ["Identity"], ["Graphics"]))
    assert "UNKNOWN CATEGORY" in lines


def test_a_requested_version_the_branch_does_not_pin_is_refused(monkeypatch):
    """Only suite selection follows --browser-version; the build reads upstream.sh.

    So asking for a version the branch does not pin builds the OLD browser and
    judges it against the NEW suite. Green, meaningless, and silent -- which is
    the worst combination available.
    """
    from camou_browser_ci import versions

    monkeypatch.setattr(versions, "read_upstream_sh", lambda: {"version": "152.0.4"})

    problem = versions.upstream_mismatch("155.0")
    assert problem and "152.0.4" in problem and "155.0" in problem

    # The legitimate flows: no input at all, or an input that agrees.
    assert versions.upstream_mismatch(None) is None
    assert versions.upstream_mismatch("152.0.4") is None
    assert versions.upstream_mismatch("  152.0.4  ") is None


def test_a_fetched_build_from_another_firefox_generation_is_refused():
    """The driver-only path downloads; the suite comes from upstream.sh.

    Those agree until an upgrade window, when upstream.sh names a Firefox nobody
    has published yet. Then a driver PR fetches the old browser and is judged by
    the new suite -- green, and about nothing.
    """
    from camou_browser_ci.versions import fetched_mismatch

    # Beta drift inside a generation is expected and fine.
    assert fetched_mismatch("official/prerelease/152.0.4-beta.30 (5720d45b)", "152.0.4") is None
    assert fetched_mismatch("152.0.4-beta.31", "152.0.4") is None
    # A generation apart is the bug.
    problem = fetched_mismatch("official/prerelease/149.0-beta.1 (x)", "152.0.4")
    assert problem and "149" in problem and "152" in problem
    # Unreadable input fails closed rather than passing by accident.
    assert fetched_mismatch("", "152.0.4")
    assert fetched_mismatch("no digits here", "152.0.4")


def test_a_fetched_build_other_than_the_pinned_release_is_refused():
    """camoucat#1186: CI pinned prerelease v159.0-beta.44, fetch installed the
    stable v159.0-beta.43, and the engine-generation check passed it."""
    from camou_browser_ci.versions import fetched_build, fetched_tag_mismatch

    assert fetched_build("official/stable/159.0-beta.43 (9315ff33)") == "159.0-beta.43"
    assert fetched_build("official/stable/158.0.8127.36-alpha.2") == "158.0.8127.36-alpha.2"
    assert fetched_tag_mismatch("official/prerelease/159.0-beta.44 (abcd1234)", "v159.0-beta.44") is None
    problem = fetched_tag_mismatch("official/stable/159.0-beta.43 (9315ff33)", "v159.0-beta.44")
    assert problem and "159.0-beta.43" in problem and "v159.0-beta.44" in problem
    # Unreadable input fails closed.
    assert fetched_tag_mismatch("", "v159.0-beta.44")
    assert fetched_tag_mismatch("official/stable", "v159.0-beta.44")


def _site_with_pins(tmp_path, monkeypatch, wrapper, driver):
    """An installed `camoutest_pin` and `camoucore.camoutest`, each with a pin."""
    import json
    import sys

    site = tmp_path / "site"
    for folder, pin in ((site / "camoutest_pin", wrapper), (site / "camoucore" / "camoutest", driver)):
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text("")
        (folder / "browser-pin.json").write_text(json.dumps(pin))
    (site / "camoucore" / "__init__.py").write_text("")
    monkeypatch.syspath_prepend(str(site))
    for name in ("camoucore", "camoucore.camoutest", "camoutest_pin"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    return site


def test_check_fetched_holds_the_fetch_to_the_installed_drivers_pin(tmp_path, monkeypatch):
    """With no --pinned-tag, the tag `ci.release stamp` wrote into the installed
    driver is the one the fetch must have installed; a `{}` pin in the
    checkout (first on sys.path when run from it) is not the installed pin."""
    import sys

    from camou_browser_ci import versions

    pin = {"tag": "v152.0.4-beta.31", "repo": "o/b", "repo_name": "Official",
           "version": "152.0.4", "build": "beta.31"}
    _site_with_pins(tmp_path, monkeypatch, {}, pin)
    checkout = tmp_path / "checkout"
    (checkout / "camoutest_pin").mkdir(parents=True)
    (checkout / "camoutest_pin" / "__init__.py").write_text("")
    (checkout / "camoutest_pin" / "browser-pin.json").write_text("{}")
    monkeypatch.setattr(versions, "REPO_ROOT", checkout)
    monkeypatch.setattr(sys, "path", [str(checkout)] + sys.path)
    monkeypatch.setattr(versions, "read_upstream_sh", lambda: {"version": "152.0.4"})

    assert versions.installed_pin_tag() == "v152.0.4-beta.31"
    # Same generation, other build: what the engine check alone let through.
    assert versions.main(["--check-fetched", "official/stable/152.0.4-beta.30 (x)"]) == 1
    assert versions.main(["--check-fetched", "official/prerelease/152.0.4-beta.31 (x)"]) == 0
    # An explicit tag wins over the installed pin.
    assert versions.main(["--check-fetched", "official/stable/152.0.4-beta.30 (x)",
                          "--pinned-tag", "v152.0.4-beta.30"]) == 0


def test_check_fetched_without_a_pin_checks_the_generation_only(tmp_path, monkeypatch):
    from camou_browser_ci import versions

    _site_with_pins(tmp_path, monkeypatch, {}, {})
    monkeypatch.setattr(versions, "read_upstream_sh", lambda: {"version": "152.0.4"})
    assert versions.installed_pin_tag() is None
    assert versions.main(["--check-fetched", "official/stable/152.0.4-beta.30 (x)"]) == 0


def test_a_skipped_suite_fails_the_run_unless_it_is_explicitly_allowed(tmp_path):
    """`--allow-skip` is the whole permission, and it is per suite.

    Without it a SKIP must stay a failure: a suite that did not run has not
    passed, and "record a skip" would otherwise be the cheapest way to make any
    gate disappear.
    """
    from camou_browser_ci.summarize import main as summarize

    _write_result(tmp_path, "sundial", results.SKIP, notes=["sundial is unreachable"])
    _write_result(tmp_path, "playwright", results.SKIP, notes=["did not feel like it"])

    # Not allowed: both are failures.
    assert summarize(["--results-dir", str(tmp_path), "--require", "sundial", "playwright"]) == 1

    # Allowing one does not allow the other.
    code = summarize([
        "--results-dir", str(tmp_path), "--require", "sundial", "playwright",
        "--allow-skip", "sundial",
    ])
    assert code == 1, "a skip for a suite outside --allow-skip must still fail"

    (tmp_path / "playwright.json").unlink()
    code = summarize([
        "--results-dir", str(tmp_path), "--require", "sundial", "--allow-skip", "sundial",
    ])
    assert code == 0


def test_an_allowed_skip_is_still_shown_as_a_skip(tmp_path):
    """Tolerated is not the same as invisible: it keeps its icon and its reason."""
    from camou_browser_ci.summarize import render

    merged = {"sundial": {
        "gate": "sundial", "status": results.SKIP, "tests": {}, "metrics": {},
        "notes": ["stealth check skipped -- sundial could not be reached"],
    }}
    markdown = render(merged, ["sundial"], [], {})
    assert "⏭️" in markdown
    assert "could not be reached" in markdown
    assert "✅ Tests passed" in markdown  # tolerated: the run still passes
    # And it must not render as a measurement that came back empty.
    assert "grade **?**" not in markdown


def test_only_a_transport_failure_counts_as_sundial_being_down():
    """An HTTP reply is an answer, and answers get judged.

    401 means the credential is wrong and 403 means the edge refused us -- both
    are this repository's problem to fix, and skipping past them would turn a
    misconfigured stealth gate into a permanently green one.
    """
    from camou_browser_ci.sundial import _unavailable_reason

    def http(code):
        return urllib.error.HTTPError("https://sundial.invalid", code, "", {}, None)

    assert _unavailable_reason(http(500))
    assert _unavailable_reason(http(503))
    assert _unavailable_reason(http(429))
    assert _unavailable_reason(urllib.error.URLError("Name or service not known"))
    assert _unavailable_reason(TimeoutError("timed out"))
    assert _unavailable_reason(ConnectionResetError("reset"))

    assert _unavailable_reason(http(401)) is None
    assert _unavailable_reason(http(403)) is None
    assert _unavailable_reason(http(404)) is None
    assert _unavailable_reason(RuntimeError("sundial rejected the credentials")) is None


def test_an_unreachable_sundial_is_a_skip_and_a_bad_credential_is_not(monkeypatch, tmp_path):
    """The gate's two exits, and the line between them.

    Down: the browser was never measured, so neither pass nor fail is true, and
    an outage on another host must not block every merge here. Rejected: sundial
    answered, and the answer was about this repository's configuration.
    """
    import camou_browser_ci.sundial as rs

    monkeypatch.setattr(rs, "_config", lambda: {
        "enabled": True, "url": "https://sundial.invalid",
        "gated_categories": ["Identity"], "ungated_categories": [], "min_pass_rate": 0.9,
    })
    monkeypatch.setenv("SUNDIAL_AUTOMATION_KEY", "a-key")
    binary = tmp_path / "fake-bin"
    binary.write_text("")

    def down(*_a, **_k):
        raise rs.SundialUnavailable("sundial could not be reached (Connection refused)")

    monkeypatch.setattr(rs, "authenticate", down)
    assert rs.gate(["--binary", str(binary), "--evidence-dir", str(tmp_path)]) == 0
    saved = json.loads((tmp_path / "sundial.json").read_text())
    assert saved["status"] == results.SKIP
    assert "could not be reached" in " ".join(saved["notes"])

    def rejected(*_a, **_k):
        raise RuntimeError("sundial rejected the credentials.")

    monkeypatch.setattr(rs, "authenticate", rejected)
    assert rs.gate(["--binary", str(binary), "--evidence-dir", str(tmp_path)]) == 1
    saved = json.loads((tmp_path / "sundial.json").read_text())
    assert saved["status"] == results.ERROR


def test_a_skip_note_cannot_carry_the_credential(monkeypatch, tmp_path):
    """The token route puts the secret in the URL, and a URLError carries it."""
    import camou_browser_ci.sundial as rs

    secret = "super-secret-automation-key"
    monkeypatch.setattr(rs, "_config", lambda: {
        "enabled": True, "url": "https://sundial.invalid",
        "gated_categories": ["Identity"], "ungated_categories": [], "min_pass_rate": 0.9,
    })
    monkeypatch.setenv("SUNDIAL_AUTOMATION_KEY", secret)
    binary = tmp_path / "fake-bin"
    binary.write_text("")

    def down(*_a, **_k):
        raise rs.SundialUnavailable(
            f"sundial could not be reached: https://sundial.invalid/automated?key={secret}"
        )

    monkeypatch.setattr(rs, "authenticate", down)
    rs.gate(["--binary", str(binary), "--evidence-dir", str(tmp_path)])
    assert secret not in (tmp_path / "sundial.json").read_text()


def test_one_route_answering_means_sundial_is_up(monkeypatch):
    """Both routes are tried, and the key one 401s whenever the secret is a
    password. That is an answer, so the failure that follows is a real one."""
    import camou_browser_ci.sundial as rs

    def key_route(*_a, **_k):
        raise RuntimeError("the automation key route returned 401 and no session cookie")

    def form_route(*_a, **_k):
        raise RuntimeError("sundial rejected the credentials.")

    monkeypatch.setattr(rs, "login_with_key", key_route)
    monkeypatch.setattr(rs, "login", form_route)
    with pytest.raises(RuntimeError) as caught:
        rs.authenticate("https://sundial.invalid", "guest", "secret")
    assert not isinstance(caught.value, rs.SundialUnavailable)

    def unreachable(*_a, **_k):
        raise rs.SundialUnavailable("sundial could not be reached (Connection refused)")

    monkeypatch.setattr(rs, "login_with_key", unreachable)
    monkeypatch.setattr(rs, "login", unreachable)
    with pytest.raises(rs.SundialUnavailable):
        rs.authenticate("https://sundial.invalid", "guest", "secret")


def test_fallback_counts_are_summed_across_shards_not_sampled():
    """Six shards each report their own share; the first shard's is not the total."""
    merged = merge_shards({
        "playwright-1of3": {
            "gate": "playwright-1of3", "status": "pass",
            "tests": {"a.py::t1": "pass"},
            "metrics": {
                "main_world_fallback_count": 2,
                "main_world_fallbacks": ["a.py::t1", "a.py::t2"],
                "isolated_world_failures": 3,
                "playwright_tag": "v1.61.0",
            },
        },
        "playwright-2of3": {
            "gate": "playwright-2of3", "status": "pass",
            "tests": {"b.py::t3": "pass"},
            "metrics": {
                "main_world_fallback_count": 4,
                "main_world_fallbacks": ["b.py::t3"],
                "isolated_world_failures": 4,
                "playwright_tag": "v1.61.0",
            },
        },
        "playwright-3of3": {
            "gate": "playwright-3of3", "status": "pass",
            "tests": {"c.py::t4": "pass"},
            "metrics": {
                "main_world_fallback_count": 0,
                "main_world_fallbacks": [],
                "isolated_world_failures": 0,
                "playwright_tag": "v1.61.0",
            },
        },
    })
    metrics = merged["playwright"]["metrics"]
    assert metrics["main_world_fallback_count"] == 6
    assert metrics["isolated_world_failures"] == 7
    assert metrics["main_world_fallbacks"] == ["a.py::t1", "a.py::t2", "b.py::t3"]
    # A property of the run as a whole is still taken once, not summed.
    assert metrics["playwright_tag"] == "v1.61.0"


def test_the_summary_publishes_the_fallback_count():
    """It is invisible in the pass/fail totals by construction -- these tests
    pass -- so if it is not on the table it is not anywhere a reviewer looks."""
    from camou_browser_ci.summarize import render

    merged = {"playwright": {
        "gate": "playwright", "status": "pass", "tests": {}, "notes": [],
        "metrics": {
            "tally": {"pass": 2229, "fail": 0, "total": 2295},
            "main_world_fallback_count": 37,
        },
    }}
    markdown = render(merged, ["playwright"], [], {})
    assert "37 via main-world fallback" in markdown


def test_a_zero_fallback_count_is_still_printed():
    """Zero is the interesting value: it is the one that means the gap closed,
    and an absent line reads the same as a line nobody added."""
    from camou_browser_ci.summarize import render

    merged = {"playwright": {
        "gate": "playwright", "status": "pass", "tests": {}, "notes": [],
        "metrics": {"tally": {"pass": 10, "fail": 0, "total": 10}, "main_world_fallback_count": 0},
    }}
    assert "0 via main-world fallback" in render(merged, ["playwright"], [], {})


def test_empty_shard_selection_is_not_a_shard_number():
    """parse_shard must read cleared-to-empty as 'no shard', not raise.

    That is what makes clearing CI_SHARD a working way to unshard one run; if
    it raised, the declared-hang pass would die on an unparseable shard instead.
    """
    assert parse_shard("") is None
    assert parse_shard(None) is None
    assert parse_shard("3/6") == (3, 6)


# Moved from camouwolf's ci/tests/test_ci.py.


def test_binary_has_no_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BINARY_ENV, raising=False)
    with pytest.raises(FileNotFoundError):
        binary_from(None)


def test_binary_from_env_and_argument(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    one.write_text("")
    two.write_text("")
    monkeypatch.setenv(BINARY_ENV, str(one))
    assert binary_from(None) == one
    assert binary_from(two) == two  # the argument wins
    with pytest.raises(FileNotFoundError):
        binary_from(tmp_path / "missing")


def test_junit_outcomes(tmp_path: Path) -> None:
    junit = tmp_path / "j.xml"
    junit.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="tests.async.test_a" name="test_ok[chromium]"/>'
        '<testcase classname="tests.async.test_a" name="test_bad"><failure message="x"/></testcase>'
        '<testcase classname="tests.async.test_a" name="test_err"><error message="x"/></testcase>'
        '<testcase classname="tests.async.test_a" name="test_skip"><skipped/></testcase>'
        '</testsuite></testsuites>'
    )
    outcomes = parse_junit(junit)
    assert sorted(outcomes.values()) == ["error", "fail", "pass", "skip"]
    assert parse_junit(tmp_path / "missing.xml") == {}


def test_a_failure_is_never_upgraded_within_a_gate(retried) -> None:
    retried(WORST)
    gate = results.GateResult(gate="g")
    gate.record("t", results.FAIL)
    gate.record("t", results.PASS)
    gate.record("u", results.PASS)
    gate.record("u", results.ERROR)
    assert gate.tests == {"t": results.FAIL, "u": results.ERROR}


def test_summary_fails_on_a_missing_required_suite(tmp_path: Path) -> None:
    results.GateResult(gate="patch_guards").finish(results.PASS).save(tmp_path)
    code = summarize.main(["--results-dir", str(tmp_path), "--require", "patch_guards", "playwright",
                           "--markdown", str(tmp_path / "s.md"), "--out", str(tmp_path / "s.json")])
    assert code == 1
    assert "playwright" in (tmp_path / "s.md").read_text()
    assert summarize.main(["--results-dir", str(tmp_path), "--require", "patch_guards",
                           "--markdown", str(tmp_path / "s.md"), "--out", str(tmp_path / "s.json")]) == 0


def test_summary_merges_shards(tmp_path: Path) -> None:
    for index, outcome in ((1, results.PASS), (2, results.FAIL)):
        gate = results.GateResult(gate=f"playwright-{index}of2")
        gate.record(f"t{index}", outcome)
        gate.metrics.update(tag="v1")
        gate.finish(outcome).save(tmp_path)
    merged = summarize.merge_shards(results.load_all(tmp_path))
    assert set(merged) == {"playwright"}
    assert merged["playwright"]["tests"] == {"t1": results.PASS, "t2": results.FAIL}
    assert merged["playwright"]["metrics"]["shards"] == 2 and merged["playwright"]["metrics"]["tag"] == "v1"
    assert merged["playwright"]["status"] == results.FAIL


def test_summary_treats_a_failed_suite_as_a_failure(tmp_path: Path) -> None:
    gate = results.GateResult(gate="build_tester")
    gate.record("x", results.FAIL)
    gate.finish(results.FAIL).save(tmp_path)
    assert summarize.main(["--results-dir", str(tmp_path), "--require", "build_tester",
                           "--markdown", str(tmp_path / "s.md"), "--out", str(tmp_path / "s.json")]) == 1


def test_sundial_only_publishes_whitelisted_keys() -> None:
    from camou_browser_ci import sundial as run_sundial

    with pytest.raises(Exception):
        run_sundial._assert_publishable({"grade": "A", "vector_name": "x"})
    assert run_sundial.is_enabled({"enabled": True}) and not run_sundial.is_enabled({})


def test_a_timed_out_command_takes_its_children_with_it(tmp_path: Path) -> None:
    import os
    import time

    from camou_browser_ci.util import run

    pidfile = tmp_path / "pid"
    result = run(["sh", "-c", f"sleep 60 & echo $! > {pidfile}; wait"], timeout=1, kill_group=True)
    assert result.code == 124
    child = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise AssertionError("the grandchild outlived the timeout")
