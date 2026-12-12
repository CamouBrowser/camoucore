"""The directory a browser probes on Linux at startup (Engine.linux_profile_dir)
exists before launch: Firefox's ~/.<name>, Chromium's ~/.config/<name>."""

import os

import pytest


def _profile_dir(launcher, home):
    return home / launcher.product.engine.linux_profile_dir.format(name=launcher.name)


def test_each_engine_probes_its_own_directory(launcher, tmp_path):
    expected = {'firefox': '.{name}', 'chromium': '.config/{name}'}[launcher.product.engine.name]
    assert _profile_dir(launcher, tmp_path) == tmp_path / expected.format(name=launcher.name)


def test_missing_linux_profile_directory_is_created(launcher, tmp_path, monkeypatch):
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setattr(launcher.pkgman, "os_name", "lin")

    profile_dir = launcher.pkgman.ensure_browser_profile_dir({"HOME": str(home)})

    assert profile_dir == _profile_dir(launcher, home)
    assert profile_dir.is_dir()


def test_existing_profile_directory_can_be_read_only(launcher, tmp_path, monkeypatch):
    home = tmp_path / "user"
    profile_dir = _profile_dir(launcher, home)
    profile_dir.mkdir(parents=True)
    monkeypatch.setattr(launcher.pkgman, "os_name", "lin")
    home.chmod(0o500)
    profile_dir.chmod(0o500)
    try:
        assert launcher.pkgman.ensure_browser_profile_dir({"HOME": str(home)}) == profile_dir
    finally:
        profile_dir.chmod(0o700)
        home.chmod(0o700)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions required")
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses directory permission bits",
)
def test_missing_profile_directory_in_read_only_home_fails_fast(launcher, tmp_path, monkeypatch):
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setattr(launcher.pkgman, "os_name", "lin")
    home.chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match=rf"{launcher.product.title} requires .*{launcher.name}.*before.*read-only"):
            launcher.pkgman.ensure_browser_profile_dir({"HOME": str(home)})
    finally:
        home.chmod(0o700)


def test_other_platforms_do_not_create_linux_profile_directory(launcher, tmp_path, monkeypatch):
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setattr(launcher.pkgman, "os_name", "mac")

    assert launcher.pkgman.ensure_browser_profile_dir({"HOME": str(home)}) is None
    assert not _profile_dir(launcher, home).exists()


def test_fetch_prepares_profile_directory(launcher, monkeypatch):
    calls = []
    monkeypatch.setattr(launcher.multiversion, "install_versioned", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher.pkgman, "ensure_browser_profile_dir", lambda: calls.append(True))
    fetcher = object.__new__(launcher.Fetcher)

    fetcher.install()

    assert calls == [True]


@pytest.mark.parametrize("old", [False, True])
def test_the_directory_is_the_launched_builds(launcher, tmp_path, monkeypatch, old):
    """A build made before a rename probes the directory of its own name."""
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setattr(launcher.pkgman, "os_name", "lin")
    product = launcher.product.alias_products[0] if old else launcher.product
    executable = tmp_path / "build" / product.launch_files["lin"]

    profile_dir = launcher.pkgman.ensure_browser_profile_dir({"HOME": str(home)}, str(executable))

    assert profile_dir == home / product.engine.linux_profile_dir.format(name=product.name)
    assert profile_dir.is_dir()
