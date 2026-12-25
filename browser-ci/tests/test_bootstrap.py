"""How a browser repository gets this package: ci/_bootstrap.py, a copy of bootstrap.py."""

import importlib.util
import io
import sys
import tarfile
import types
import urllib.error
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def bootstrap(tmp_path, monkeypatch):
    """bootstrap.py loaded as a browser repository's ci/_bootstrap.py, its ref in tmp."""
    ci = tmp_path / "ci"
    ci.mkdir()
    (ci / "_bootstrap.py").write_bytes((SRC / "camou_browser_ci" / "bootstrap.py").read_bytes())
    (ci / "browser-ci-ref").write_text(COMMIT + "\n")
    spec = importlib.util.spec_from_file_location("fixture_bootstrap", ci / "_bootstrap.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv(module.CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.delenv(module.SOURCE_ENV, raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    return module


def _tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
                continue
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve(monkeypatch, bootstrap, data, seen):
    def urlopen(url, timeout):
        seen.append(url)
        return _Response(data)

    monkeypatch.setattr(bootstrap.urllib.request, "urlopen", urlopen)


ROOT = f"camoucore-{COMMIT}"
GOOD = {
    f"{ROOT}/browser-ci/src/camou_browser_ci/__init__.py": b"MARK = 1\n",
    f"{ROOT}/browser-ci/src/camou_browser_ci/util.py": b"",
    f"{ROOT}/python/core/src/virtdisplay.py": b"not wanted",
    f"{ROOT}/browser-ci/tests/test_x.py": b"not wanted",
}


def test_the_ref_is_a_full_commit(bootstrap):
    assert bootstrap.ref() == COMMIT
    bootstrap.REF_FILE.write_text("main\n")
    with pytest.raises(RuntimeError, match="full camoucore commit"):
        bootstrap.ref()


def test_it_fetches_the_commits_package_once_and_puts_it_on_the_path(bootstrap, monkeypatch):
    seen = []
    _serve(monkeypatch, bootstrap, _tarball(GOOD), seen)
    root = bootstrap.load()
    assert seen == [f"https://codeload.github.com/CamouBrowser/camoucore/tar.gz/{COMMIT}"]
    assert sys.path[0] == str(root)
    assert (root / "camou_browser_ci" / "__init__.py").read_bytes() == b"MARK = 1\n"
    # Only browser-ci/src comes out of the tarball.
    assert sorted(p.name for p in root.rglob("*") if p.is_file()) == ["__init__.py", "util.py"]
    # A commit never changes, so the second load is the cache.
    assert bootstrap.load() == root and len(seen) == 1


@pytest.mark.parametrize("failures, asked", [
    ([503, 429, TimeoutError("slow"), ConnectionResetError("reset")], 5),
    ([503] * 5, 5),
    ([404], 1),
])
def test_a_busy_github_is_asked_again_and_a_refusal_is_not(bootstrap, monkeypatch, failures, asked):
    answers, seen = [*failures, _tarball(GOOD)], []

    def urlopen(url, timeout):
        seen.append(url)
        answer = answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(url, answer, "no", {}, None)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)

    monkeypatch.setattr(bootstrap.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(bootstrap, "time", types.SimpleNamespace(sleep=lambda seconds: None), raising=False)
    if len(failures) == 4:
        assert (bootstrap.load() / "camou_browser_ci" / "__init__.py").is_file()
    else:
        with pytest.raises(urllib.error.HTTPError):
            bootstrap.load()
        assert not (bootstrap.cache_root() / COMMIT).exists()
    assert len(seen) == asked


def test_an_entry_that_could_write_elsewhere_is_refused(bootstrap, monkeypatch):
    bad = dict(GOOD)
    bad[f"{ROOT}/browser-ci/src/camou_browser_ci/link.py"] = None
    _serve(monkeypatch, bootstrap, _tarball(bad), [])
    with pytest.raises(RuntimeError, match="refusing"):
        bootstrap.load()
    # Nothing half-extracted is left for the next load to trust.
    assert not (Path(bootstrap.cache_root()) / COMMIT).exists()


def test_a_tarball_without_the_package_is_refused(bootstrap, monkeypatch):
    _serve(monkeypatch, bootstrap, _tarball({f"{ROOT}/README.md": b""}), [])
    with pytest.raises(RuntimeError, match="no browser-ci/src"):
        bootstrap.load()


def test_a_local_checkout_stands_in_off_ci(bootstrap, monkeypatch, tmp_path):
    monkeypatch.setenv(bootstrap.SOURCE_ENV, str(tmp_path / "checkout" / "browser-ci"))
    assert bootstrap.load() == (tmp_path / "checkout" / "browser-ci" / "src").resolve()
    # CI runs what ci/browser-ci-ref names, never a checkout the runner happens to have.
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(RuntimeError, match="local run"):
        bootstrap.load()
