"""A browser pull request and a camoucore pull request that need each other.

Each side names the other in one file, and its CI then tests against the
other's head instead of the other's release:

    <browser repository>/ci/driver-ref       a camoucore branch, or a full commit
    camoucore/python/<launcher>/browser-ref  pull/<number> in the launcher's
                                             Official repository, or a full commit

This module is the one reader of both files, the resolver from a browser-ref to
the build that browser repository's CI uploaded, and the pair's landing order
(camoucore's RELEASING.md, "A paired change"): `next_step` says what a pair in
a given state does next, and camoucore's scripts/pair.py prints it.

Stdlib only and no configured Browser: camoucore's own scripts run it from a
checkout, and a browser repository runs `check_driver_ref` through its ci/.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

CAMOUCORE = "CamouBrowser/camoucore"
# The only owner whose repositories `--apply` writes to. A step in any other
# repository is printed for its maintainer and never performed.
APPLY_OWNER = "camoubrowser"
SHA = re.compile(r"[0-9a-f]{40}")
PULL = re.compile(r"pull/([1-9][0-9]*)")
# camoucore's allow-list of fork owners whose pull requests' builds its CI may run.
FORK_OWNERS = Path(".github") / "browser-fork-owners"
DRIVER_REF = "ci/driver-ref"
GREEN = frozenset({"success", "skipped", "neutral"})


# --------------------------------------------------------------------------
# the two ref files
# --------------------------------------------------------------------------

def ref_in(text: str) -> str:
    """The one ref a ref file holds; lines starting with `#` are comments. "" when it holds none."""
    refs = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if len(refs) > 1:
        raise ValueError(f"a ref file holds one ref, not {len(refs)}: {', '.join(refs)}")
    return refs[0] if refs else ""


def _ref_file(path: Path) -> str:
    try:
        return ref_in(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""


def browser_ref_path(launcher: str) -> str:
    return f"python/{launcher}/browser-ref"


def driver_ref(root: Path) -> str:
    """The camoucore ref a browser checkout's CI installs, or "" for the pinned release."""
    return _ref_file(root / DRIVER_REF)


def browser_ref(root: Path, launcher: str) -> str:
    """The browser build a camoucore checkout's CI tests `launcher` on, or "" for the newest release."""
    return _ref_file(root / browser_ref_path(launcher))


def parse_browser_ref(value: str) -> Tuple[Optional[int], Optional[str]]:
    """(pull request number, None) or (None, commit) for a browser-ref's value."""
    pull = PULL.fullmatch(value)
    if pull:
        return int(pull[1]), None
    if SHA.fullmatch(value):
        return None, value
    raise ValueError(f"a browser-ref is pull/<number> or a full 40-character commit, not {value!r}")


def fork_owners(root: Path) -> FrozenSet[str]:
    """The owners in camoucore's .github/browser-fork-owners, lower-cased."""
    text = (root / FORK_OWNERS).read_text(encoding="utf-8")
    return frozenset(ln.strip().lower() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#"))


def trusted(head_repo: Optional[str], official: str, owners: FrozenSet[str]) -> bool:
    """Whether a build made from `head_repo`'s code may run in camoucore's CI."""
    if not head_repo:
        return False
    return head_repo.lower() == official.lower() or head_repo.split("/")[0].lower() in owners


# --------------------------------------------------------------------------
# GitHub
# --------------------------------------------------------------------------

class NotFound(Exception):
    pass


class GitHub:
    """The REST API, with the token of the environment or, on a desk, of `gh`."""

    def __init__(self, token: Optional[str] = None) -> None:
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""

    @classmethod
    def from_gh(cls) -> "GitHub":
        made = cls()
        if not made.token:
            try:
                made.token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                                            check=True).stdout.strip()
            except (OSError, subprocess.CalledProcessError):
                raise SystemExit("no GitHub token: set GH_TOKEN, or sign in with `gh auth login`") from None
        return made

    def send(self, method: str, path: str, body: Optional[dict] = None) -> Any:
        request = urllib.request.Request(
            f"https://api.github.com/{path}", method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Accept": "application/vnd.github+json"})
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - a fixed GitHub URL
                data = response.read()
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise NotFound(path) from None
            raise
        return json.loads(data) if data else None

    def get(self, path: str) -> Any:
        return self.send("GET", path)


def _file(github: GitHub, repo: str, path: str, ref: str) -> Optional[dict]:
    try:
        found = github.get(f"repos/{repo}/contents/{path}?ref={urllib.parse.quote(ref, safe='')}")
    except NotFound:
        return None
    return {"sha": found["sha"], "text": base64.b64decode(found["content"]).decode("utf-8")}


# --------------------------------------------------------------------------
# camoucore: the build a browser-ref names
# --------------------------------------------------------------------------

class BuildUnavailable(Exception):
    """Why a browser-ref's build cannot be used. Never a reason to test the release instead."""


def find_build(github: GitHub, repo: str, ref: str, artifact: str, owners: FrozenSet[str]) -> Dict[str, str]:
    """The live `artifact` that `repo`'s CI uploaded for the commit `ref` names.

    Only a run made from the Official repository's own code, or from a fork
    whose owner camoucore's allow-list names, is considered: the build is
    executed, so who built it is checked on the run GitHub recorded, not on
    anything the ref says.
    """
    number, sha = parse_browser_ref(ref)
    merged = ""
    if number is not None:
        try:
            pull = github.get(f"repos/{repo}/pulls/{number}")
        except NotFound:
            raise BuildUnavailable(f"{repo} has no pull request {number}") from None
        sha = pull["head"]["sha"]
        if pull.get("merged"):
            merged = (f" {repo}#{number} is merged: write its merge commit {pull['merge_commit_sha']} instead, "
                      "or delete the file once a release holds it.")
    where = f"{repo}@{sha}" + (f" (pull/{number})" if number is not None else "")
    runs = github.get(f"repos/{repo}/actions/runs?head_sha={sha}&per_page=100")["workflow_runs"]
    if not runs:
        raise BuildUnavailable(f"{repo}'s CI has not run on {where}.{merged}")
    mine = [r for r in runs if trusted((r.get("head_repository") or {}).get("full_name"), repo, owners)]
    if not mine:
        builders = sorted({(r.get("head_repository") or {}).get("full_name") or "a deleted fork" for r in runs})
        raise BuildUnavailable(
            f"{where} was built from {', '.join(builders)}, which is neither {repo} nor a fork whose owner "
            f"{FORK_OWNERS} lists. Its build is not run here.")
    expired: List[dict] = []
    for run in sorted(mine, key=lambda r: r["run_started_at"], reverse=True):
        found = github.get(f"repos/{repo}/actions/runs/{run['id']}/artifacts?name={artifact}")["artifacts"]
        for item in found:
            if item["expired"]:
                expired.append({**item, "run": run})
                continue
            return {"source": "build", "repo": repo, "ref": ref, "commit": sha, "run_id": str(run["id"]),
                    "run_url": run["html_url"], "artifact": artifact, "url": item["archive_download_url"],
                    "size": str(item["size_in_bytes"]), "built_at": item["created_at"],
                    "expires_at": item["expires_at"]}
    if expired:
        last = expired[0]
        raise BuildUnavailable(
            f"the {artifact} build of {where} expired on {last['expires_at']}. Rebuild it by re-running "
            f"{last['run']['html_url']} (gh run rerun {last['run']['id']} --repo {repo}), then re-run this job."
            f"{merged}")
    newest = max(mine, key=lambda r: r["run_started_at"])
    state = "is still running" if newest["status"] != "completed" else f"ended {newest.get('conclusion')}"
    raise BuildUnavailable(
        f"{repo}'s CI has uploaded no {artifact} for {where}: {newest['html_url']} {state}. "
        f"Re-run this job once its build job has finished.{merged}")


def browser_under_test(root: Path, launcher: str, official: str, artifact: str, github: GitHub,
                       release: Callable[[], Dict[str, str]]) -> Dict[str, str]:
    """What camoucore's CI runs `launcher` on: its browser-ref's build when one is set, else `release()`.

    A set ref whose build cannot be had raises BuildUnavailable. Testing the
    release instead would pass or fail for a browser the pull request is not about.
    """
    ref = browser_ref(root, launcher)
    if not ref:
        found = release()
        return {"source": "release", "ref": found["tag"], **found}
    return find_build(github, official, ref, artifact, fork_owners(root))


def release_blocker(root: Path, launchers: Tuple[str, ...]) -> Optional[str]:
    """Why camoucore's main may not hold, and a release may not be cut from, this checkout; or None.

    A browser-ref names a build that expires within days and that no user can
    install: a release tested on it would be stamped with nothing, and main
    would turn red when the build expired.
    """
    held = {launcher: ref for launcher in launchers if (ref := browser_ref(root, launcher))}
    if not held:
        return None
    files = ", ".join(f"{browser_ref_path(launcher)} ({ref})" for launcher, ref in held.items())
    return (f"{files} is set: CI tested an unreleased browser. A browser-ref lives on a pull request only; "
            "release the browser, then delete the file (RELEASING.md, \"A paired change\").")


# --------------------------------------------------------------------------
# a browser repository: what ci/driver-ref may hold on main
# --------------------------------------------------------------------------

def driver_ref_problem(ref: str, github: GitHub, on_main: bool) -> Optional[str]:
    """Why `ref` may not be a browser repository's ci/driver-ref, or None.

    A pull request names the camoucore branch it is developed against. On main
    the ref is a commit: a branch is deleted when its pull request merges, and
    main's CI would then fail on a change it never made.
    """
    if not ref or SHA.fullmatch(ref) or not on_main:
        return None
    try:
        head = github.get(f"repos/{CAMOUCORE}/branches/{urllib.parse.quote(ref, safe='')}")["commit"]["sha"]
    except NotFound:
        return (f"{DRIVER_REF} names {ref}, which is not a branch of {CAMOUCORE} (deleted when its pull "
                "request merged?). On main it holds a full commit, or nothing once that camoucore is "
                "released and pinned.")
    return (f"{DRIVER_REF} names the {CAMOUCORE} branch {ref}, which moves and is deleted when its "
            f"pull request merges. On main it holds a full commit: write {head}.")


def check_driver_ref(root: Path, argv: Optional[List[str]] = None, github: Optional[GitHub] = None) -> int:
    """A browser repository's `python3 -m ci.check_driver_ref [--on-main]`."""
    ap = argparse.ArgumentParser(description=driver_ref_problem.__doc__)
    ap.add_argument("--on-main", action="store_true", help="the checkout is main, not a pull request")
    args = ap.parse_args(argv)
    ref = driver_ref(root)
    problem = driver_ref_problem(ref, github or GitHub(), args.on_main)
    if problem:
        print(f"::error file={DRIVER_REF}::{problem}")
        return 1
    print(f"{DRIVER_REF}: {ref or 'empty (the pinned camoucore release)'}")
    return 0


# --------------------------------------------------------------------------
# the pair
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Side:
    """One of the pair's pull requests, and how its CI stands on its head."""

    repo: str
    number: int
    state: str  # "open", "merged" or "closed"
    branch: str
    head: str
    head_repo: str
    merge_commit: str = ""
    # The ref file at its head: ci/driver-ref, or python/<launcher>/browser-ref.
    ref: str = ""
    # True when every check on the head passed, False when one failed, None while any runs.
    green: Optional[bool] = None
    # When CI first saw the head, and when the attempt that counts started.
    pushed_at: str = ""
    tested_at: str = ""
    run_id: str = ""

    @property
    def name(self) -> str:
        return f"{self.repo}#{self.number}"


@dataclass(frozen=True)
class Pair:
    launcher: str
    browser: Side
    driver: Side
    fork_trusted: bool = True
    # When the browser head's build was uploaded ("" while there is none).
    built_at: str = ""
    # The browser release that holds the browser side's merge commit.
    browser_release: str = ""
    # The camoucore release that holds the driver side's merge commit.
    driver_release: str = ""
    # The browser repository's main: its ci/driver-ref and the camoucore its wrapper pins.
    main_driver_ref: str = ""
    main_pin: str = ""


@dataclass(frozen=True)
class Step:
    """What the pair does next: said in `text`, done by hand with `commands`."""

    text: str
    commands: Tuple[str, ...] = ()
    # What --apply performs: ("write", repo, branch, path, content), ("delete",
    # repo, branch, path), ("merge", repo, number) or ("rerun", repo, run id).
    action: Optional[tuple] = None
    done: bool = False


def _edit(side: Side, path: str, content: str, why: str) -> Step:
    if content:
        commands = (f"printf '%s\\n' {content} > {path}",
                    f"git add {path} && git commit -m 'Test against {content}' && git push")
        action = ("write", side.repo, side.branch, path, content)
    else:
        commands = (f"git rm {path}", f"git commit -m 'Test against the release' && git push")
        action = ("delete", side.repo, side.branch, path)
    return Step(f"{why} On {side.name}'s branch {side.branch}:", commands, action)


def _ci(side: Side) -> Optional[Step]:
    if side.green is None:
        return Step(f"Wait for {side.name}'s CI on {side.head[:12]}.")
    if not side.green:
        return Step(f"{side.name}'s CI failed on {side.head[:12]}: fix it. A pair lands green on both sides.")
    return None


def _rerun(side: Side, why: str) -> Step:
    return Step(f"{why} Re-run {side.name}'s CI.",
                (f"gh run rerun {side.run_id} --repo {side.repo}",), ("rerun", side.repo, side.run_id))


def next_step(pair: Pair) -> Step:
    """The one thing a pair in this state does next (RELEASING.md, "A paired change")."""
    browser, driver, launcher = pair.browser, pair.driver, pair.launcher
    ref_path = browser_ref_path(launcher)
    if "closed" in (browser.state, driver.state):
        closed = browser if browser.state == "closed" else driver
        return Step(f"{closed.name} was closed without merging: there is no pair to land. Empty the other "
                    "side's ref file before it merges.")
    if driver.head_repo.lower() != CAMOUCORE.lower():
        return Step(f"{driver.name} comes from {driver.head_repo}. A browser repository's CI checks camoucore "
                    f"out of {CAMOUCORE}, so the driver side of a pair is a branch there.")
    if driver.state == "merged" and browser.state == "open":
        return Step(f"{driver.name} merged before {browser.name}: the browser side lands and is released first. "
                    f"camoucore's main now needs an unreleased browser; merge and release {browser.name}.")

    if browser.state == "open":
        if not pair.fork_trusted:
            return Step(f"{browser.name} is built from {browser.head_repo}, whose owner {FORK_OWNERS} does not "
                        "list: camoucore's CI will not run its build. Open it from a branch of "
                        f"{browser.repo} or of a listed fork.")
        if driver.ref != f"pull/{browser.number}":
            return _edit(driver, ref_path, f"pull/{browser.number}",
                         f"{driver.name} does not test {browser.name}'s build.")
        pinned = bool(SHA.fullmatch(browser.ref))
        if browser.ref not in (driver.branch, driver.head):
            if not pinned:
                return _edit(browser, DRIVER_REF, driver.branch,
                             f"{browser.name} does not test {driver.name}'s branch.")
            return _edit(browser, DRIVER_REF, driver.head,
                         f"{browser.name} is pinned to {browser.ref[:12]}, which is no longer {driver.name}'s head.")
        waiting = _ci(browser) or _ci(driver)
        if waiting:
            return waiting
        if not pinned and browser.tested_at < driver.pushed_at:
            return _rerun(browser, f"{browser.name}'s CI started before {driver.name}'s head {driver.head[:12]} "
                                   "was pushed, so it tested an older driver.")
        if not pair.built_at or driver.tested_at < pair.built_at:
            return _rerun(driver, f"{driver.name}'s CI started before {browser.name}'s head {browser.head[:12]} "
                                  "was built, so it tested an older browser.")
        if not pinned:
            return _edit(browser, DRIVER_REF, driver.head,
                         "Both sides are green on each other's heads. Pin the browser side to the driver's "
                         "commit, so its main never names a branch.")
        return Step(f"Merge {browser.name}: it is green on {driver.name}'s head {driver.head[:12]}, and "
                    f"{driver.name} is green on its build. Do not force-push {driver.branch} from here on: "
                    f"{browser.repo}'s main will name that commit.",
                    (f"gh pr merge {browser.number} --repo {browser.repo} --squash",),
                    ("merge", browser.repo, browser.number))

    # The browser side is on its main.
    if driver.state == "open":
        if not pair.browser_release:
            return Step(f"Release the browser: no {browser.repo} release holds {browser.name}'s merge commit "
                        f"{browser.merge_commit[:12]} yet. While ci/driver-ref is set the release publishes the "
                        f"browser alone, which is what {driver.name} needs. If {driver.name}'s CI must run again "
                        f"before then, write that merge commit to {ref_path}: the pull request's own build expires.",
                        (f"gh workflow run release.yml --repo {browser.repo} --ref main",))
        if driver.ref:
            return _edit(driver, ref_path, "",
                         f"{browser.repo} {pair.browser_release} holds {browser.name}. Delete {ref_path} so "
                         f"{driver.name} is tested on that release, as camoucore's main will be.")
        return _ci(driver) or Step(
            f"Merge {driver.name}: it is green on {browser.repo} {pair.browser_release}.",
            (f"gh pr merge {driver.number} --repo {driver.repo} --squash",),
            ("merge", driver.repo, driver.number))

    # Both are merged.
    if not pair.browser_release:
        return Step(f"Release the browser: {driver.name} is on camoucore's main, and no {browser.repo} release "
                    f"holds {browser.name}'s merge commit {browser.merge_commit[:12]} yet.",
                    (f"gh workflow run release.yml --repo {browser.repo} --ref main",))
    if not pair.driver_release:
        return Step(f"Release camoucore (RELEASING.md, \"Steps\"): no release holds {driver.name}'s merge commit "
                    f"{driver.merge_commit[:12]} yet.")
    version = pair.driver_release.removeprefix("v")
    if pair.main_driver_ref or pair.main_pin != version:
        return Step(f"Open a pull request in {browser.repo} that empties {DRIVER_REF} and pins camoucore "
                    f"{version} in the wrapper (pyproject.toml and npm/package.json). Its main still "
                    + (f"names camoucore {pair.main_driver_ref[:12]}" if pair.main_driver_ref
                       else f"pins camoucore {pair.main_pin}") + ".")
    return Step(f"Landed: {browser.repo} {pair.browser_release} and camoucore {pair.driver_release} hold the "
                f"pair, and {browser.repo}'s wrapper pins that camoucore. Nothing is left to do.", done=True)


# --------------------------------------------------------------------------
# reading a pair from GitHub
# --------------------------------------------------------------------------

PR = re.compile(r"(?:https://github\.com/)?([\w.-]+/[\w.-]+)(?:#|/pull/)([1-9][0-9]*)/?")


def parse_pull(value: str) -> Tuple[str, int]:
    """("owner/repo", number) from owner/repo#12 or a pull request's URL."""
    found = PR.fullmatch(value)
    if not found:
        raise ValueError(f"{value!r} is not a pull request: give owner/repo#number or its URL")
    return found[1], int(found[2])


def _side(github: GitHub, repo: str, number: int, ref_path: str) -> Side:
    pull = github.get(f"repos/{repo}/pulls/{number}")
    head = pull["head"]["sha"]
    state = "merged" if pull.get("merged") else pull["state"]
    checks = github.get(f"repos/{repo}/commits/{head}/check-runs?per_page=100")["check_runs"]
    green: Optional[bool] = None
    if any(c["status"] == "completed" and c["conclusion"] not in GREEN for c in checks):
        green = False
    elif checks and all(c["status"] == "completed" for c in checks):
        green = True
    runs = github.get(f"repos/{repo}/actions/runs?head_sha={head}&per_page=100")["workflow_runs"]
    first = min(runs, key=lambda r: r["run_started_at"], default=None)
    found = _file(github, repo, ref_path, head)
    return Side(
        repo=repo, number=number, state=state, branch=pull["head"]["ref"], head=head,
        head_repo=(pull["head"].get("repo") or {}).get("full_name") or "",
        merge_commit=(pull.get("merge_commit_sha") or "") if state == "merged" else "",
        ref=ref_in(found["text"]) if found else "", green=green,
        pushed_at=min((r["created_at"] for r in runs), default=""),
        # The oldest attempt still standing: every job of every run started at or after it.
        tested_at=first["run_started_at"] if first else "",
        run_id=str(first["id"]) if first else "")


def _holds(github: GitHub, repo: str, commit: str, tag: str) -> bool:
    """Whether `tag` is `commit` or a descendant of it."""
    try:
        status = github.get(f"repos/{repo}/compare/{commit}...{urllib.parse.quote(tag, safe='')}")["status"]
    except NotFound:
        return False
    return status in ("ahead", "identical")


VERSION_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?")


def _version_key(tag: str) -> Tuple[int, int, int, float]:
    major, minor, patch, beta = VERSION_TAG.fullmatch(tag).groups()  # type: ignore[union-attr]
    return int(major), int(minor), int(patch), float("inf") if beta is None else float(beta)


def _driver_release(github: GitHub, commit: str) -> str:
    """camoucore's newest release tag when it holds `commit`, else ""."""
    tags = [t["name"] for t in github.get(f"repos/{CAMOUCORE}/tags?per_page=100") if VERSION_TAG.fullmatch(t["name"])]
    newest = max(tags, key=_version_key, default="")
    return newest if newest and _holds(github, CAMOUCORE, commit, newest) else ""


PIN = re.compile(r'"camoucore\s*==\s*([^"\s;]+)"')


def gather(github: GitHub, launcher: str, official: str, browser_pull: Tuple[str, int],
           driver_pull: Tuple[str, int], owners: FrozenSet[str], artifact: str,
           newest_release: Callable[[], str]) -> Pair:
    """The pair's state, read from GitHub. `newest_release` gives the launcher's newest browser release tag."""
    browser = _side(github, *browser_pull, DRIVER_REF)
    driver = _side(github, *driver_pull, browser_ref_path(launcher))
    built_at = ""
    if browser.state == "open" and trusted(browser.head_repo, official, owners):
        try:
            built_at = find_build(github, official, browser.head, artifact, owners)["built_at"]
        except BuildUnavailable:
            pass
    browser_release = driver_release = main_ref = main_pin = ""
    if browser.state == "merged":
        tag = newest_release()
        if _holds(github, official, browser.merge_commit, tag):
            browser_release = tag
        if driver.state == "merged":
            driver_release = _driver_release(github, driver.merge_commit)
            ref_file = _file(github, official, DRIVER_REF, "main")
            main_ref = ref_in(ref_file["text"]) if ref_file else ""
            pyproject = (_file(github, official, f"packages/{launcher}/pypi/pyproject.toml", "main")
                         or _file(github, official, "pyproject.toml", "main"))
            pin = PIN.search(pyproject["text"]) if pyproject else None
            main_pin = pin[1] if pin else ""
    return Pair(launcher=launcher, browser=browser, driver=driver,
                fork_trusted=trusted(browser.head_repo, official, owners), built_at=built_at,
                browser_release=browser_release, driver_release=driver_release,
                main_driver_ref=main_ref, main_pin=main_pin)


# --------------------------------------------------------------------------
# --apply
# --------------------------------------------------------------------------

class Refused(Exception):
    pass


def apply(github: GitHub, step: Step) -> str:
    """Perform `step.action`, in a CamouBrowser repository only. Returns what was done."""
    if step.action is None:
        raise Refused("this step is not one --apply performs; it is done by hand")
    kind, repo, *rest = step.action
    if repo.split("/")[0].lower() != APPLY_OWNER:
        raise Refused(f"--apply never writes to {repo}: the step is its maintainer's, with the commands above")
    if kind == "merge":
        github.send("PUT", f"repos/{repo}/pulls/{rest[0]}/merge", {"merge_method": "squash"})
        return f"merged {repo}#{rest[0]}"
    if kind == "rerun":
        github.send("POST", f"repos/{repo}/actions/runs/{rest[0]}/rerun")
        return f"re-ran {repo} run {rest[0]}"
    branch, path = rest[0], rest[1]
    existing = _file(github, repo, path, branch)
    if kind == "write":
        body = {"message": f"Test against {rest[2]}", "branch": branch,
                "content": base64.b64encode(f"{rest[2]}\n".encode()).decode()}
        if existing:
            body["sha"] = existing["sha"]
        github.send("PUT", f"repos/{repo}/contents/{path}", body)
        return f"wrote {rest[2]} to {path} on {repo}'s {branch}"
    if existing:
        github.send("DELETE", f"repos/{repo}/contents/{path}",
                    {"message": "Test against the release", "branch": branch, "sha": existing["sha"]})
    return f"deleted {path} on {repo}'s {branch}"


def report(pair: Pair, step: Step) -> str:
    def side(label: str, s: Side) -> str:
        ci = {True: "green", False: "failed", None: "running"}[s.green]
        return f"  {label:8} {s.name}  {s.state}  head {s.head[:12]}  CI {ci}  ref {s.ref or '(none)'}"

    lines = [f"{pair.launcher} pair", side("browser", pair.browser), side("driver", pair.driver), "",
             ("Done: " if step.done else "Next: ") + step.text]
    lines += [f"    {command}" for command in step.commands]
    return "\n".join(lines)


def main(root: Path, officials: Dict[str, str], artifacts: Dict[str, str],
         newest_release: Callable[[str], str], argv: Optional[List[str]] = None) -> int:
    """scripts/pair.py: `officials` and `artifacts` are keyed by launcher."""
    ap = argparse.ArgumentParser(
        description="Check a paired browser and camoucore pull request and print the next step of landing "
                    "them (RELEASING.md, \"A paired change\").")
    ap.add_argument("pulls", nargs=2, metavar="PULL",
                    help="the two pull requests, as owner/repo#number or URLs, in either order")
    ap.add_argument("--apply", action="store_true",
                    help="perform the step when it is in a CamouBrowser repository; never in another")
    args = ap.parse_args(argv)
    try:
        pulls = [parse_pull(p) for p in args.pulls]
    except ValueError as err:
        ap.error(str(err))
    driver_pull = next((p for p in pulls if p[0].lower() == CAMOUCORE.lower()), None)
    browser_pull = next((p for p in pulls if p[0].lower() != CAMOUCORE.lower()), None)
    launcher = next((name for name, repo in officials.items()
                     if browser_pull and repo.lower() == browser_pull[0].lower()), None)
    if not driver_pull or not browser_pull or not launcher:
        ap.error(f"a pair is one pull request in {CAMOUCORE} and one in a launcher's Official repository "
                 f"({', '.join(sorted(officials.values()))})")
    github = GitHub.from_gh()
    try:
        pair = gather(github, launcher, officials[launcher], browser_pull, driver_pull, fork_owners(root),
                      artifacts[launcher], lambda: newest_release(launcher))
    except NotFound as err:
        print(f"GitHub has no {err}", file=sys.stderr)
        return 1
    step = next_step(pair)
    print(report(pair, step))
    if args.apply and not step.done:
        try:
            print(f"\nApplied: {apply(github, step)}. Run this again for the step after.")
        except Refused as err:
            print(f"\nNot applied: {err}.")
    return 0
