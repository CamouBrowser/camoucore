"""A paired browser and camoucore pull request: the two ref files, the build a
browser-ref names, and the order a pair lands in (RELEASING.md, "A paired change").

GitHub is a table of responses here; nothing reaches the network.
"""

import base64
import dataclasses
from pathlib import Path

import json
import pytest

from camou_browser_ci import pair
from camou_browser_ci.check_no_driver import camoucore_ref

ROOT = Path(__file__).resolve().parents[2]
OFFICIAL = "owner/browser"
OWNERS = frozenset({"friend"})
A, B, C = "a" * 40, "b" * 40, "c" * 40


class FakeGitHub:
    """GET answers from `pages`; a path it lacks is a 404. Every write is recorded."""

    def __init__(self, pages=None):
        self.pages = dict(pages or {})
        self.asked = []
        self.sent = []

    def get(self, path):
        self.asked.append(path)
        if path not in self.pages:
            raise pair.NotFound(path)
        return self.pages[path]

    def send(self, method, path, body=None):
        self.sent.append((method, path, body))


def run(run_id, head_repo, started="2026-01-02T00:00:00Z", status="completed", conclusion="success"):
    return {"id": run_id, "head_repository": head_repo and {"full_name": head_repo}, "status": status,
            "conclusion": conclusion, "created_at": started, "run_started_at": started,
            "html_url": f"https://github.com/{OFFICIAL}/actions/runs/{run_id}"}


def artifact(artifact_id, expired=False):
    return {"id": artifact_id, "expired": expired, "size_in_bytes": 1250000000,
            "created_at": "2026-01-02T01:00:00Z", "expires_at": "2026-01-05T01:00:00Z",
            "archive_download_url": f"https://api.github.com/repos/{OFFICIAL}/actions/artifacts/{artifact_id}/zip"}


def builds(sha, runs, artifacts, pull=None):
    """The pages find_build reads for `sha`: its runs, and each run's artifacts."""
    pages = {f"repos/{OFFICIAL}/actions/runs?head_sha={sha}&per_page=100": {"workflow_runs": runs}}
    for run_id, found in artifacts.items():
        pages[f"repos/{OFFICIAL}/actions/runs/{run_id}/artifacts?name=dist"] = {"artifacts": found}
    if pull:
        pages[f"repos/{OFFICIAL}/pulls/{pull['number']}"] = pull
    return pages


def pull_page(number, sha, merged=False, merge_commit=None):
    return {"number": number, "head": {"sha": sha}, "merged": merged, "merge_commit_sha": merge_commit}


# -- the ref files ---------------------------------------------------------

def test_a_ref_file_holds_one_ref_and_comments():
    assert pair.ref_in("") == ""
    assert pair.ref_in("# why\n\n  feature-branch  \n") == "feature-branch"
    assert pair.ref_in("# only a comment\n") == ""
    with pytest.raises(ValueError, match="one ref, not 2"):
        pair.ref_in("one\ntwo\n")


def test_each_side_reads_its_own_file(tmp_path):
    assert pair.driver_ref(tmp_path) == "" and pair.browser_ref(tmp_path, "camoutest") == ""
    (tmp_path / "ci").mkdir()
    (tmp_path / "ci" / "driver-ref").write_text("# the driver side\nfeature\n")
    (tmp_path / "python" / "camoutest").mkdir(parents=True)
    (tmp_path / "python" / "camoutest" / "browser-ref").write_text("pull/12\n")
    assert pair.driver_ref(tmp_path) == "feature"
    assert pair.browser_ref(tmp_path, "camoutest") == "pull/12"
    assert pair.browser_ref(tmp_path, "other") == ""


def test_check_no_driver_reads_the_driver_ref_the_same_way(tmp_path):
    # It kept the comment as part of the ref, and asked GitHub for a branch of that name.
    (tmp_path / "pyproject.toml").write_text('dependencies = ["camoucore==0.6.5"]\n')
    (tmp_path / "ci").mkdir()
    (tmp_path / "ci" / "driver-ref").write_text("# until 0.7.1 ships\nfeature-branch\n")
    assert camoucore_ref(tmp_path) == "feature-branch"
    (tmp_path / "ci" / "driver-ref").write_text("# emptied\n")
    assert camoucore_ref(tmp_path) == "v0.6.5"


def test_a_browser_ref_is_a_pull_request_or_a_full_commit():
    assert pair.parse_browser_ref("pull/1189") == (1189, None)
    assert pair.parse_browser_ref(A) == (None, A)
    for bad in ("main", "feature-branch", "pull/0", "pull/12/head", "#12", A[:12], A.upper(), "v159.0-beta.44"):
        with pytest.raises(ValueError, match="pull/<number> or a full 40-character commit"):
            pair.parse_browser_ref(bad)


def test_the_allow_list_is_owners_one_per_line(tmp_path):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "browser-fork-owners").write_text("# who\nFriend\n\n other \n")
    assert pair.fork_owners(tmp_path) == {"friend", "other"}


def test_this_repository_trusts_the_forks_it_names():
    assert pair.fork_owners(ROOT) == {"jwriter20"}


def test_only_the_official_repository_and_listed_owners_are_trusted():
    assert pair.trusted("owner/browser", OFFICIAL, OWNERS)
    assert pair.trusted("Owner/Browser", OFFICIAL, OWNERS)
    assert pair.trusted("Friend/browser", OFFICIAL, OWNERS)
    assert pair.trusted("friend/renamed-fork", OFFICIAL, OWNERS)
    # The Official owner's other repositories are not the Official repository.
    assert not pair.trusted("owner/other", OFFICIAL, OWNERS)
    assert not pair.trusted("stranger/browser", OFFICIAL, OWNERS)
    assert not pair.trusted("friendly/browser", OFFICIAL, OWNERS)
    assert not pair.trusted(None, OFFICIAL, OWNERS)
    assert not pair.trusted("", OFFICIAL, OWNERS)


# -- the build a browser-ref names -----------------------------------------

def test_a_pull_requests_build_is_its_heads_artifact():
    github = FakeGitHub(builds(A, [run(7, "friend/browser")], {7: [artifact(70)]}, pull_page(12, A)))
    found = pair.find_build(github, OFFICIAL, "pull/12", "dist", OWNERS)
    assert found == {
        "source": "build", "repo": OFFICIAL, "ref": "pull/12", "commit": A, "run_id": "7",
        "run_url": f"https://github.com/{OFFICIAL}/actions/runs/7", "artifact": "dist",
        "url": f"https://api.github.com/repos/{OFFICIAL}/actions/artifacts/70/zip", "size": "1250000000",
        "built_at": "2026-01-02T01:00:00Z", "expires_at": "2026-01-05T01:00:00Z"}


def test_a_commits_build_is_found_without_a_pull_request():
    github = FakeGitHub(builds(B, [run(8, OFFICIAL)], {8: [artifact(80)]}))
    found = pair.find_build(github, OFFICIAL, B, "dist", OWNERS)
    assert (found["commit"], found["run_id"], found["ref"]) == (B, "8", B)
    assert not any("/pulls/" in path for path in github.asked)


@pytest.mark.parametrize("builder, named", [("stranger/browser", "stranger/browser"), (None, "a deleted fork")])
def test_a_build_from_an_unlisted_fork_is_never_used(builder, named):
    github = FakeGitHub(builds(A, [run(7, builder)], {7: [artifact(70)]}, pull_page(12, A)))
    with pytest.raises(pair.BuildUnavailable, match=f"built from {named}.*not run here"):
        pair.find_build(github, OFFICIAL, "pull/12", "dist", OWNERS)
    # Refused on who built it, before its artifacts are even listed.
    assert not any("/artifacts" in path for path in github.asked)


def test_an_unlisted_forks_run_of_the_same_commit_does_not_lend_its_build():
    runs = [run(9, "stranger/browser", started="2026-01-03T00:00:00Z"), run(7, "friend/browser")]
    github = FakeGitHub(builds(A, runs, {7: [artifact(70)], 9: [artifact(90)]}))
    assert pair.find_build(github, OFFICIAL, A, "dist", OWNERS)["run_id"] == "7"
    assert not any("/runs/9/" in path for path in github.asked)


def test_the_newest_run_with_a_live_build_wins():
    runs = [run(7, OFFICIAL, started="2026-01-01T00:00:00Z"), run(8, OFFICIAL, started="2026-01-03T00:00:00Z"),
            run(9, OFFICIAL, started="2026-01-04T00:00:00Z")]
    github = FakeGitHub(builds(A, runs, {7: [artifact(70)], 8: [artifact(80)], 9: []}))
    assert pair.find_build(github, OFFICIAL, A, "dist", OWNERS)["run_id"] == "8"


def test_an_expired_build_fails_and_says_how_to_rebuild_it():
    github = FakeGitHub(builds(A, [run(7, OFFICIAL)], {7: [artifact(70, expired=True)]}, pull_page(12, A)))
    with pytest.raises(pair.BuildUnavailable) as err:
        pair.find_build(github, OFFICIAL, "pull/12", "dist", OWNERS)
    message = str(err.value)
    assert "expired on 2026-01-05T01:00:00Z" in message
    assert f"gh run rerun 7 --repo {OFFICIAL}" in message
    assert "merge commit" not in message


def test_a_merged_pull_requests_expired_build_points_at_its_merge_commit():
    github = FakeGitHub(builds(A, [run(7, OFFICIAL)], {7: [artifact(70, expired=True)]},
                               pull_page(12, A, merged=True, merge_commit=C)))
    with pytest.raises(pair.BuildUnavailable, match=f"is merged: write its merge commit {C}"):
        pair.find_build(github, OFFICIAL, "pull/12", "dist", OWNERS)


def test_a_build_that_is_not_there_yet_fails_and_says_to_wait():
    github = FakeGitHub(builds(A, [run(7, OFFICIAL, status="in_progress", conclusion=None)], {7: []}))
    with pytest.raises(pair.BuildUnavailable, match="uploaded no dist.*is still running.*Re-run this job"):
        pair.find_build(github, OFFICIAL, A, "dist", OWNERS)
    github = FakeGitHub(builds(A, [run(7, OFFICIAL, conclusion="failure")], {7: []}))
    with pytest.raises(pair.BuildUnavailable, match="ended failure"):
        pair.find_build(github, OFFICIAL, A, "dist", OWNERS)


def test_a_commit_ci_never_ran_on_and_a_missing_pull_request_fail():
    with pytest.raises(pair.BuildUnavailable, match="CI has not run on"):
        pair.find_build(FakeGitHub(builds(A, [], {})), OFFICIAL, A, "dist", OWNERS)
    with pytest.raises(pair.BuildUnavailable, match="has no pull request 12"):
        pair.find_build(FakeGitHub(), OFFICIAL, "pull/12", "dist", OWNERS)


def checkout(tmp_path, ref=None, owners="friend\n"):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "browser-fork-owners").write_text(owners)
    (tmp_path / "python" / "camoutest").mkdir(parents=True)
    if ref is not None:
        (tmp_path / "python" / "camoutest" / "browser-ref").write_text(ref)
    return tmp_path


def release():
    return {"tag": "v1.0-beta.1", "repo": OFFICIAL, "url": "https://example.invalid/browser.zip"}


def test_without_a_browser_ref_the_release_is_tested(tmp_path):
    github = FakeGitHub()
    found = pair.browser_under_test(checkout(tmp_path), "camoutest", OFFICIAL, "dist", github, release)
    assert found == {"source": "release", "ref": "v1.0-beta.1", **release()}
    assert github.asked == []


def test_with_a_browser_ref_its_build_is_tested(tmp_path):
    github = FakeGitHub(builds(A, [run(7, "friend/browser")], {7: [artifact(70)]}, pull_page(12, A)))
    found = pair.browser_under_test(checkout(tmp_path, "pull/12\n"), "camoutest", OFFICIAL, "dist", github,
                                    release)
    assert (found["source"], found["commit"]) == ("build", A)
    assert "tag" not in found


def test_a_browser_ref_whose_build_cannot_be_had_never_falls_back_to_the_release(tmp_path):
    def no_release():
        raise AssertionError("the release was resolved for a set browser-ref")

    root = checkout(tmp_path, "pull/12\n")
    expired = FakeGitHub(builds(A, [run(7, OFFICIAL)], {7: [artifact(70, expired=True)]}, pull_page(12, A)))
    with pytest.raises(pair.BuildUnavailable):
        pair.browser_under_test(root, "camoutest", OFFICIAL, "dist", expired, no_release)
    (root / "python" / "camoutest" / "browser-ref").write_text("some-branch\n")
    with pytest.raises(ValueError):
        pair.browser_under_test(root, "camoutest", OFFICIAL, "dist", FakeGitHub(), no_release)


def test_the_allow_list_read_is_the_checkouts(tmp_path):
    github = FakeGitHub(builds(A, [run(7, "friend/browser")], {7: [artifact(70)]}, pull_page(12, A)))
    root = checkout(tmp_path, "pull/12\n", owners="# nobody\n")
    with pytest.raises(pair.BuildUnavailable, match="not run here"):
        pair.browser_under_test(root, "camoutest", OFFICIAL, "dist", github, release)


def test_a_set_browser_ref_blocks_main_and_a_release(tmp_path):
    root = checkout(tmp_path)
    (root / "python" / "other").mkdir()
    assert pair.release_blocker(root, ("camoutest", "other")) is None
    (root / "python" / "camoutest" / "browser-ref").write_text("# not set\n")
    assert pair.release_blocker(root, ("camoutest", "other")) is None
    (root / "python" / "other" / "browser-ref").write_text(f"{A}\n")
    blocker = pair.release_blocker(root, ("camoutest", "other"))
    assert f"python/other/browser-ref ({A}) is set" in blocker and "camoutest" not in blocker
    # A launcher is blocked by its own ref only.
    assert pair.release_blocker(root, ("camoutest",)) is None


# -- a browser repository's ci/driver-ref on main ---------------------------

def branches(**heads):
    return FakeGitHub({f"repos/{pair.CAMOUCORE}/branches/{name}": {"commit": {"sha": sha}}
                       for name, sha in heads.items()})


def test_a_pull_request_may_name_a_camoucore_branch():
    github = branches(feature=A)
    assert pair.driver_ref_problem("feature", github, on_main=False) is None
    assert pair.driver_ref_problem("gone", github, on_main=False) is None
    assert github.asked == []


def test_main_holds_a_commit_or_nothing():
    github = branches(feature=A)
    assert pair.driver_ref_problem("", github, on_main=True) is None
    assert pair.driver_ref_problem(B, github, on_main=True) is None
    assert github.asked == []


def test_main_naming_a_live_branch_fails_with_the_commit_to_write():
    problem = pair.driver_ref_problem("feature", branches(feature=A), on_main=True)
    assert "names the CamouBrowser/camoucore branch feature" in problem and f"write {A}" in problem


def test_main_naming_a_deleted_branch_fails():
    problem = pair.driver_ref_problem("feature/x", branches(other=A), on_main=True)
    assert "names feature/x, which is not a branch of CamouBrowser/camoucore" in problem


def test_check_driver_ref_is_the_exit_status(tmp_path, capsys):
    (tmp_path / "ci").mkdir()
    github = branches(feature=A)
    assert pair.check_driver_ref(tmp_path, ["--on-main"], github) == 0
    (tmp_path / "ci" / "driver-ref").write_text("feature\n")
    assert pair.check_driver_ref(tmp_path, [], github) == 0
    assert pair.check_driver_ref(tmp_path, ["--on-main"], github) == 1
    assert "::error file=ci/driver-ref::" in capsys.readouterr().out
    (tmp_path / "ci" / "driver-ref").write_text(f"{A}\n")
    assert pair.check_driver_ref(tmp_path, ["--on-main"], github) == 0


# -- the landing order ------------------------------------------------------

T1, T2, T3, T4 = (f"2026-01-0{day}T00:00:00Z" for day in (1, 2, 3, 4))
BROWSER = pair.Side(repo=OFFICIAL, number=12, state="open", branch="browser-side", head=A,
                    head_repo="friend/browser", ref="driver-side", green=True, pushed_at=T2, tested_at=T2,
                    run_id="100")
DRIVER = pair.Side(repo=pair.CAMOUCORE, number=56, state="open", branch="driver-side", head=B,
                   head_repo=pair.CAMOUCORE, ref="pull/12", green=True, pushed_at=T1, tested_at=T4, run_id="200")
# Each names the other, both are green, and each was tested on the other's head.
READY = pair.Pair(launcher="camoutest", browser=BROWSER, driver=DRIVER, built_at=T3)


def change(base=READY, browser=None, driver=None, **fields):
    return dataclasses.replace(
        base, browser=dataclasses.replace(base.browser, **(browser or {})),
        driver=dataclasses.replace(base.driver, **(driver or {})), **fields)


def test_the_driver_side_must_name_the_browser_pull_request():
    for ref in ("", "pull/11", A):
        step = pair.next_step(change(driver={"ref": ref}))
        assert step.action == ("write", pair.CAMOUCORE, "driver-side", "python/camoutest/browser-ref", "pull/12")


def test_the_browser_side_must_name_the_driver_branch():
    for ref in ("", "another-branch"):
        step = pair.next_step(change(browser={"ref": ref}))
        assert step.action == ("write", OFFICIAL, "browser-side", "ci/driver-ref", "driver-side")


def test_a_pin_that_is_no_longer_the_drivers_head_is_moved():
    step = pair.next_step(change(browser={"ref": C}))
    assert step.action == ("write", OFFICIAL, "browser-side", "ci/driver-ref", B)


def test_a_browser_pull_request_from_an_unlisted_fork_cannot_be_paired():
    step = pair.next_step(change(fork_trusted=False))
    assert "will not run its build" in step.text and step.action is None


def test_the_driver_side_is_a_camoucore_branch():
    step = pair.next_step(change(driver={"head_repo": "friend/camoucore"}))
    assert "comes from friend/camoucore" in step.text and step.action is None


@pytest.mark.parametrize("side", ["browser", "driver"])
def test_both_sides_are_green_before_anything_lands(side):
    waiting = pair.next_step(change(**{side: {"green": None}}))
    assert waiting.text.startswith("Wait for") and waiting.action is None
    failed = pair.next_step(change(**{side: {"green": False}}))
    assert "CI failed" in failed.text and failed.action is None


def test_a_browser_run_older_than_the_drivers_head_is_run_again():
    step = pair.next_step(change(driver={"pushed_at": T3}, built_at=T3))
    assert step.action == ("rerun", OFFICIAL, "100") and "tested an older driver" in step.text


def test_a_driver_run_older_than_the_browsers_build_is_run_again():
    for stale in (change(driver={"tested_at": T2}), change(built_at="")):
        step = pair.next_step(stale)
        assert step.action == ("rerun", pair.CAMOUCORE, "200") and "tested an older browser" in step.text


def test_a_ready_pair_pins_the_browser_side_to_the_drivers_commit():
    step = pair.next_step(READY)
    assert step.action == ("write", OFFICIAL, "browser-side", "ci/driver-ref", B)
    assert "never names a branch" in step.text


PINNED = change(browser={"ref": B, "head": C})


def test_a_pinned_green_pair_merges_the_browser_side_first():
    step = pair.next_step(PINNED)
    assert step.action == ("merge", OFFICIAL, 12)
    assert step.commands == (f"gh pr merge 12 --repo {OFFICIAL} --squash",)
    # Pinned to the driver's head, the browser needs no run newer than that head's push.
    assert pair.next_step(change(PINNED, driver={"pushed_at": T3})).action == ("merge", OFFICIAL, 12)


def test_the_pin_commit_is_a_new_browser_head_the_driver_is_tested_on_again():
    step = pair.next_step(change(PINNED, built_at="2026-01-05T00:00:00Z"))
    assert step.action == ("rerun", pair.CAMOUCORE, "200")


def test_the_driver_never_merges_first():
    step = pair.next_step(change(PINNED, driver={"state": "merged", "merge_commit": C}))
    assert "merged before" in step.text and step.action is None


MERGED = change(PINNED, browser={"state": "merged", "merge_commit": C})


def test_a_merged_browser_side_is_released_before_the_driver_moves():
    step = pair.next_step(MERGED)
    assert step.text.startswith("Release the browser") and step.action is None
    assert step.commands == (f"gh workflow run release.yml --repo {OFFICIAL} --ref main",)


def test_once_released_the_driver_drops_its_ref():
    step = pair.next_step(change(MERGED, browser_release="v1.0-beta.2"))
    assert step.action == ("delete", pair.CAMOUCORE, "driver-side", "python/camoutest/browser-ref")
    assert step.commands[0] == "git rm python/camoutest/browser-ref"


RELEASED = change(MERGED, browser_release="v1.0-beta.2", driver={"ref": ""})


def test_the_driver_merges_green_on_the_release_with_no_ref():
    assert pair.next_step(RELEASED).action == ("merge", pair.CAMOUCORE, 56)
    assert pair.next_step(change(RELEASED, driver={"green": None})).text.startswith("Wait for")
    assert "CI failed" in pair.next_step(change(RELEASED, driver={"green": False})).text


BOTH = change(RELEASED, driver={"state": "merged", "merge_commit": A}, main_driver_ref=B, main_pin="0.7.0")


def test_both_merged_camoucore_is_released_next():
    step = pair.next_step(BOTH)
    assert step.text.startswith("Release camoucore") and step.action is None and not step.commands


def test_both_merged_with_no_browser_release_releases_the_browser_first():
    assert pair.next_step(change(BOTH, browser_release="")).text.startswith("Release the browser")


def test_the_browser_then_empties_its_ref_and_pins_the_release():
    step = pair.next_step(change(BOTH, driver_release="v0.7.1"))
    assert "empties ci/driver-ref and pins camoucore 0.7.1" in step.text and step.action is None
    assert not step.done
    # Emptied but still on the old pin, or pinned with the ref left behind: not landed.
    assert not pair.next_step(change(BOTH, driver_release="v0.7.1", main_driver_ref="")).done
    assert not pair.next_step(change(BOTH, driver_release="v0.7.1", main_pin="0.7.1")).done


def test_a_landed_pair_has_nothing_left():
    step = pair.next_step(change(BOTH, driver_release="v0.7.1", main_driver_ref="", main_pin="0.7.1"))
    assert step.done and step.action is None


@pytest.mark.parametrize("side", ["browser", "driver"])
def test_a_closed_side_ends_the_pair(side):
    step = pair.next_step(change(**{side: {"state": "closed"}}))
    assert "closed without merging" in step.text and step.action is None


# -- --apply ----------------------------------------------------------------

def contents(repo, path, branch, text=None):
    key = f"repos/{repo}/contents/{path}?ref={branch}"
    if text is None:
        return {}
    return {key: {"sha": "blob1", "content": base64.b64encode(text.encode()).decode()}}


@pytest.mark.parametrize("action", [
    ("write", "daijro/camoucat", "browser-side", "ci/driver-ref", B),
    ("delete", "daijro/camoucat", "browser-side", "ci/driver-ref"),
    ("merge", "daijro/camoucat", 12),
    ("rerun", "daijro/camoucat", "100"),
    ("merge", "friend/camoucore", 12),
    ("merge", "CamouBrowserX/camoucore", 12),
])
def test_apply_never_touches_a_repository_outside_camoubrowser(action):
    github = FakeGitHub()
    with pytest.raises(pair.Refused, match="never writes to"):
        pair.apply(github, pair.Step("x", action=action))
    assert github.sent == [] and github.asked == []


def test_apply_does_nothing_for_a_step_done_by_hand():
    github = FakeGitHub()
    with pytest.raises(pair.Refused, match="done by hand"):
        pair.apply(github, pair.Step("Release camoucore"))
    assert github.sent == []


def test_no_step_of_the_landing_order_releases_or_merges_outside_camoubrowser():
    # Every state above, with the browser in a repository that is not CamouBrowser's.
    states = [READY, PINNED, MERGED, RELEASED, BOTH, change(BOTH, driver_release="v0.7.1"),
              change(browser={"ref": ""}), change(driver={"tested_at": T2})]
    for state in states:
        github = FakeGitHub(contents(pair.CAMOUCORE, "python/camoutest/browser-ref", "driver-side", "pull/12\n"))
        step = pair.next_step(state)
        try:
            pair.apply(github, step)
        except pair.Refused:
            assert github.sent == []
        assert all(f"repos/{pair.CAMOUCORE}/" in path for _, path, _ in github.sent), step
        assert not any("release" in path or "dispatches" in path for _, path, _ in github.sent)


def test_apply_writes_a_ref_onto_the_pull_requests_branch():
    path = "python/camoutest/browser-ref"
    github = FakeGitHub()
    pair.apply(github, pair.Step("x", action=("write", pair.CAMOUCORE, "driver-side", path, "pull/12")))
    method, sent_path, body = github.sent[0]
    assert (method, sent_path) == ("PUT", f"repos/{pair.CAMOUCORE}/contents/{path}")
    assert body["branch"] == "driver-side" and base64.b64decode(body["content"]) == b"pull/12\n"
    assert "sha" not in body
    # Replacing a file names the blob it replaces.
    github = FakeGitHub(contents(pair.CAMOUCORE, path, "driver-side", "pull/11\n"))
    pair.apply(github, pair.Step("x", action=("write", pair.CAMOUCORE, "driver-side", path, "pull/12")))
    assert github.sent[0][2]["sha"] == "blob1"


def test_apply_deletes_a_ref_and_is_content_when_it_is_already_gone():
    path = "python/camoutest/browser-ref"
    action = ("delete", pair.CAMOUCORE, "driver-side", path)
    github = FakeGitHub(contents(pair.CAMOUCORE, path, "driver-side", "pull/12\n"))
    pair.apply(github, pair.Step("x", action=action))
    assert github.sent == [("DELETE", f"repos/{pair.CAMOUCORE}/contents/{path}",
                            {"message": "Test against the release", "branch": "driver-side", "sha": "blob1"})]
    github = FakeGitHub()
    pair.apply(github, pair.Step("x", action=action))
    assert github.sent == []


def test_apply_merges_and_reruns_in_camoubrowser():
    github = FakeGitHub()
    pair.apply(github, pair.Step("x", action=("merge", "CamouBrowser/camouwolf", 12)))
    pair.apply(github, pair.Step("x", action=("rerun", pair.CAMOUCORE, "200")))
    assert github.sent == [
        ("PUT", "repos/CamouBrowser/camouwolf/pulls/12/merge", {"merge_method": "squash"}),
        ("POST", f"repos/{pair.CAMOUCORE}/actions/runs/200/rerun", None)]


# -- reading a pair from GitHub ---------------------------------------------

def test_a_pull_request_is_named_by_shorthand_or_url():
    assert pair.parse_pull("daijro/camoucat#1189") == ("daijro/camoucat", 1189)
    assert pair.parse_pull("https://github.com/CamouBrowser/camoucore/pull/40") == ("CamouBrowser/camoucore", 40)
    assert pair.parse_pull("https://github.com/CamouBrowser/camoucore/pull/40/") == ("CamouBrowser/camoucore", 40)
    for bad in ("1189", "camoucat#1189", "https://github.com/daijro/camoucat/issues/5", "daijro/camoucat#0"):
        with pytest.raises(ValueError, match="is not a pull request"):
            pair.parse_pull(bad)


def side_pages(repo, number, head, branch, head_repo, ref_path, ref, checks, runs, merged=False,
               merge_commit=None, state="open"):
    pages = {
        f"repos/{repo}/pulls/{number}": {
            "number": number, "state": state, "merged": merged, "merge_commit_sha": merge_commit,
            "head": {"sha": head, "ref": branch, "repo": {"full_name": head_repo}}},
        f"repos/{repo}/commits/{head}/check-runs?per_page=100": {"check_runs": checks},
        f"repos/{repo}/actions/runs?head_sha={head}&per_page=100": {"workflow_runs": runs},
    }
    if ref is not None:
        pages.update(contents(repo, ref_path, head, ref))
    return pages


def check(conclusion="success", status="completed"):
    return {"status": status, "conclusion": conclusion}


def gathered(pages, newest="v1.0-beta.1"):
    return pair.gather(FakeGitHub(pages), "camoutest", OFFICIAL, (OFFICIAL, 12), (pair.CAMOUCORE, 56), OWNERS,
                       "dist", lambda: newest)


def test_an_open_pair_is_read_from_both_pull_requests():
    pages = {
        **side_pages(OFFICIAL, 12, A, "browser-side", "friend/browser", "ci/driver-ref", "# pair\ndriver-side\n",
                     [check(), check("skipped")], [run(100, "friend/browser", started=T2)]),
        **side_pages(pair.CAMOUCORE, 56, B, "driver-side", pair.CAMOUCORE, "python/camoutest/browser-ref",
                     "pull/12\n", [check(), check(None, "in_progress")],
                     [run(201, pair.CAMOUCORE, started=T4), run(200, pair.CAMOUCORE, started=T3)]),
        f"repos/{OFFICIAL}/actions/runs/100/artifacts?name=dist": {"artifacts": [artifact(70)]},
    }
    found = gathered(pages)
    assert found.browser == pair.Side(
        repo=OFFICIAL, number=12, state="open", branch="browser-side", head=A, head_repo="friend/browser",
        ref="driver-side", green=True, pushed_at=T2, tested_at=T2, run_id="100")
    # One check still running: not green yet. The oldest run standing is the one that counts.
    assert (found.driver.green, found.driver.ref, found.driver.tested_at, found.driver.run_id) == (
        None, "pull/12", T3, "200")
    assert found.driver.merge_commit == "" and found.fork_trusted
    assert found.built_at == "2026-01-02T01:00:00Z"
    assert pair.next_step(found).text.startswith("Wait for CamouBrowser/camoucore#56")


def test_a_failed_check_and_an_unlisted_fork_are_read_as_such():
    pages = {
        **side_pages(OFFICIAL, 12, A, "browser-side", "stranger/browser", "ci/driver-ref", None,
                     [check(), check("failure")], [run(100, "stranger/browser")]),
        **side_pages(pair.CAMOUCORE, 56, B, "driver-side", pair.CAMOUCORE, "python/camoutest/browser-ref",
                     None, [], []),
    }
    found = gathered(pages)
    assert found.browser.green is False and found.browser.ref == "" and not found.fork_trusted
    assert found.driver.green is None and found.built_at == ""


@pytest.mark.parametrize("path", ["packages/camoutest/pypi/pyproject.toml", "pyproject.toml"])
def test_a_merged_pair_reads_the_releases_and_the_browsers_main(path):
    merged_browser, merged_driver = "d" * 40, "e" * 40
    pages = {
        **side_pages(OFFICIAL, 12, A, "browser-side", "friend/browser", "ci/driver-ref", f"{B}\n",
                     [check()], [run(100, "friend/browser")], merged=True, merge_commit=merged_browser,
                     state="closed"),
        **side_pages(pair.CAMOUCORE, 56, B, "driver-side", pair.CAMOUCORE, "python/camoutest/browser-ref",
                     None, [check()], [run(200, pair.CAMOUCORE)], merged=True, merge_commit=merged_driver,
                     state="closed"),
        f"repos/{OFFICIAL}/compare/{merged_browser}...v1.0-beta.2": {"status": "ahead"},
        f"repos/{pair.CAMOUCORE}/tags?per_page=100": [
            {"name": "v0.7.0"}, {"name": "v0.10.0-beta.1"}, {"name": "v0.9.0"}, {"name": "nightly"},
            {"name": "v0.10.0"}],
        f"repos/{pair.CAMOUCORE}/compare/{merged_driver}...v0.10.0": {"status": "identical"},
        **contents(OFFICIAL, "ci/driver-ref", "main", f"{B}\n"),
        **contents(OFFICIAL, path, "main", 'dependencies = [\n    "camoucore==0.7.0",\n]\n'),
    }
    found = gathered(pages, newest="v1.0-beta.2")
    assert (found.browser.state, found.browser.merge_commit) == ("merged", merged_browser)
    assert (found.browser_release, found.driver_release) == ("v1.0-beta.2", "v0.10.0")
    assert (found.main_driver_ref, found.main_pin) == (B, "0.7.0")
    assert "pins camoucore 0.10.0" in pair.next_step(found).text
    # A release cut before the merge does not hold it.
    pages[f"repos/{OFFICIAL}/compare/{merged_browser}...v1.0-beta.2"] = {"status": "behind"}
    pages[f"repos/{pair.CAMOUCORE}/compare/{merged_driver}...v0.10.0"] = {"status": "diverged"}
    found = gathered(pages, newest="v1.0-beta.2")
    assert (found.browser_release, found.driver_release) == ("", "")


def test_the_report_names_both_sides_and_the_step():
    text = pair.report(PINNED, pair.next_step(PINNED))
    assert f"browser  {OFFICIAL}#12  open" in text and "driver   CamouBrowser/camoucore#56  open" in text
    assert f"    gh pr merge 12 --repo {OFFICIAL} --squash" in text


# -- camoucore's scripts/browser-release.py, which CI and the release run ----

def load_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("browser_release", ROOT / "scripts" / "browser-release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script(tmp_path, monkeypatch):
    """scripts/browser-release.py over a checkout of one launcher, camoutest."""
    module = load_script()
    root = checkout(tmp_path)
    (root / "python" / "camoutest" / "src").mkdir()
    (root / "python" / "camoutest" / "src" / "repos.yml").write_text(
        f"browsers:\n  - repo: {OFFICIAL}, mirror/browser\n    name: Official\n")
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "PYTHON", root / "python")
    monkeypatch.setattr(module, "LAUNCHERS", ("camoutest",))
    monkeypatch.setitem(module.BUILDS, "camoutest", ("dist", "dist.tar.zst"))
    return module


def test_every_launcher_has_a_build_artifact():
    real = load_script()
    assert real.LAUNCHERS and set(real.LAUNCHERS) <= set(real.BUILDS)


def test_the_release_stamp_is_refused_while_the_launchers_browser_ref_is_set(script, tmp_path, monkeypatch):
    monkeypatch.setattr(script, "release_sha256", lambda repo, tag: {"browser.zip": "ab" * 32})
    pin = tmp_path / "python" / "camoutest" / "src" / "browser-pin.json"
    (tmp_path / "python" / "camoutest" / "browser-ref").write_text("pull/12\n")
    with pytest.raises(SystemExit, match=r"python/camoutest/browser-ref \(pull/12\) is set"):
        script.stamp("camoutest", OFFICIAL, "v1.0-beta.1")
    assert not pin.exists()
    (tmp_path / "python" / "camoutest" / "browser-ref").unlink()
    script.stamp("camoutest", OFFICIAL, "v1.0-beta.1")
    assert '"tag": "v1.0-beta.1"' in pin.read_text()
    assert json.loads(pin.read_text())["sha256"] == {"browser.zip": "ab" * 32}


def test_refs_warns_on_a_pull_request_and_fails_main_and_a_release(script, tmp_path, capsys):
    assert script.refs(forbid=True) == 0
    (tmp_path / "python" / "camoutest" / "browser-ref").write_text("pull/12\n")
    assert script.refs(forbid=False) == 0
    assert "::warning::python/camoutest/browser-ref (pull/12) is set" in capsys.readouterr().out
    assert script.refs(forbid=True) == 1
    assert "::error::python/camoutest/browser-ref (pull/12) is set" in capsys.readouterr().out


def test_resolve_fails_on_a_build_that_cannot_be_had(script, tmp_path, monkeypatch):
    github = FakeGitHub(builds(A, [run(7, "stranger/browser")], {7: [artifact(70)]}, pull_page(12, A)))
    monkeypatch.setattr(script.pair, "GitHub", lambda: github)
    monkeypatch.setattr(script, "newest_release", lambda launcher: pytest.fail("fell back to the release"))
    (tmp_path / "python" / "camoutest" / "browser-ref").write_text("pull/12\n")
    with pytest.raises(SystemExit, match="::error file=python/camoutest/browser-ref::.*not run here"):
        script.resolve("camoutest")
    github.pages.update(builds(A, [run(7, "friend/browser")], {7: [artifact(70)]}))
    found = script.resolve("camoutest")
    assert (found["source"], found["archive"], found["executable"]) == ("build", "dist.tar.zst", "camoutest")
