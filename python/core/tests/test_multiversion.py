"""A launcher's builds installed side by side (camoucore.launcher.multiversion):
the install scan and specifier lookup, removal bookkeeping, and the install
itself, in either archive layout."""

import hashlib
import io
import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from camoucore.exceptions import CorruptedDownload
from camoucore.launcher.pkgman import AvailableVersion


def _add(launcher, repo, folder, data):
    d = launcher.multiversion.browsers_dir / repo / folder
    d.mkdir(parents=True)
    (d / "version.json").write_text(json.dumps(data))
    return d


def test_lists_installs_by_repo_then_version_descending_and_finds_them(launcher):
    _add(launcher, "official", "152.0.4-beta.29", {"version": "152.0.4", "build": "beta.29"})
    _add(launcher, "official", "152.0.4-beta.30-3a7958c8",
         {"version": "152.0.4", "build": "beta.30", "sha256": "3a7958c8ffff"})
    _add(launcher, "Zed", "1.0-alpha.1", {"version": "1.0", "build": "alpha.1"})
    (launcher.multiversion.browsers_dir / ".hidden" / "x").mkdir(parents=True)

    mv = launcher.multiversion
    installed = mv.list_installed()
    assert [v.relative_path for v in installed] == [
        "browsers/official/152.0.4-beta.30-3a7958c8",
        "browsers/official/152.0.4-beta.29",
        "browsers/Zed/1.0-alpha.1",
    ]
    assert installed[0].channel_path == "official/stable/152.0.4-beta.30"
    assert mv.find_installed_version("beta.29") == installed[1].path
    assert mv.find_installed_version("official/beta.30") == installed[0].path
    assert mv.find_installed_version("nope") is None


def test_auto_selects_the_first_install_when_no_channel_or_pin_is_set(launcher):
    d = _add(launcher, "official", "152.0.4-beta.30", {"version": "152.0.4", "build": "beta.30"})
    mv = launcher.multiversion
    assert mv.get_active_path() == d
    assert mv.load_config()["active_version"] == "browsers/official/152.0.4-beta.30"
    mv.save_config({"channel": "official/stable"})
    assert mv.get_active_path() is None


def test_remove_version_prunes_empty_parents_and_repoints_the_active_version(launcher):
    mv = launcher.multiversion
    a = _add(launcher, "official", "152.0.4-beta.30", {"version": "152.0.4", "build": "beta.30"})
    b = _add(launcher, "other", "1.0-beta.1", {"version": "1.0", "build": "beta.1"})
    mv.set_active("browsers/other/1.0-beta.1")

    assert mv.remove_version(b)
    assert not b.parent.exists()
    assert mv.load_config()["active_version"] == "browsers/official/152.0.4-beta.30"
    assert mv.remove_version(a)
    assert not mv.browsers_dir.exists()
    assert mv.load_config()["active_version"] is None
    assert not mv.remove_version(a)


def test_an_empty_cache_names_the_launchers_fetch(launcher, capsys):
    launcher.multiversion.print_tree()
    assert f"Run `{launcher.name} fetch` to install." in capsys.readouterr().out


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buffer.getvalue()


def _fetcher(launcher, archive, meanwhile=lambda: None):
    """A fetcher of `archive` as 152.0.4-beta.30, and the folder it installs to.
    `meanwhile` runs while it downloads: what another process does."""
    sha256 = hashlib.sha256(archive).hexdigest()

    class Fetcher(launcher.Fetcher):
        @staticmethod
        def download_file(file, url):
            meanwhile()
            file.write(archive)
            file.flush()
            return file

    fetcher = Fetcher(selected_version=AvailableVersion(
        version=launcher.Version(build="beta.30", version="152.0.4"),
        url="https://example.invalid/browser.zip",
        is_prerelease=False,
        sha256=sha256,
    ))
    return fetcher, launcher.root / "browsers" / "official" / f"152.0.4-beta.30-{sha256[:8]}"


@pytest.mark.parametrize("layout,files,expected", [
    # camoufox's zips hold the build's files at the root.
    ("flat", {"browser-bin": "x", "application.ini": "y"}, ["application.ini", "browser-bin"]),
    # camouwolf's hold one <name>-<version>-<build>/ directory: its contents are the install.
    ("one directory", {"top/browser-bin": "x", "top/lib.so": "y"}, ["browser-bin", "lib.so"]),
    # A macOS zip holding only the app bundle keeps it.
    ("app bundle", {"Browser.app/Contents/Info.plist": "x"}, ["Browser.app"]),
])
def test_install_puts_the_build_directly_in_its_folder(launcher, monkeypatch, capsys, layout, files, expected):
    fetcher, folder = _fetcher(launcher, _zip(files))
    assert fetcher.install() is None
    assert sorted(p.name for p in folder.iterdir()) == sorted(expected + ["version.json"])
    assert json.loads((folder / "version.json").read_text())["sha256"][:8] == folder.name[-8:]
    assert (launcher.root / ".0.5_FLAG").exists()
    if launcher.pkgman.os_name == "lin":
        profile = launcher.product.engine.linux_profile_dir.format(name=launcher.name)
        assert (launcher.root.parent / "home" / profile).is_dir()
    out = capsys.readouterr().out
    assert f"Extracting {launcher.product.title}: " in out
    assert f"{launcher.product.title} v152.0.4-beta.30 installed." in out


ARCHIVE = _zip({"top/browser-bin": "x", "top/lib.so": "y"})


def _connection_lost():
    raise ConnectionError("connection lost")


def _files(folder):
    return sorted(p.name for p in folder.iterdir())


def test_a_launch_during_the_first_download_leaves_both_with_one_good_build(launcher, monkeypatch):
    theirs, folder = _fetcher(launcher, ARCHIVE)
    monkeypatch.setattr(launcher.pkgman, "new_fetcher", lambda: theirs)

    def launch():
        assert launcher.pkgman.browser_path() == folder
        (folder / "in-use").write_text("")

    ours, _ = _fetcher(launcher, ARCHIVE, meanwhile=launch)
    ours.install()

    # The build that was finished first is the one that stays.
    assert _files(folder) == ["browser-bin", "in-use", "lib.so", "version.json"]
    assert _files(folder.parent) == [folder.name]
    assert launcher.pkgman.browser_path(download_if_missing=False) == folder


def test_a_failed_install_leaves_anothers_finished_build_alone(launcher):
    theirs, folder = _fetcher(launcher, ARCHIVE)

    def finish_theirs_and_fail():
        theirs.install()
        _connection_lost()

    ours, _ = _fetcher(launcher, ARCHIVE, meanwhile=finish_theirs_and_fail)
    with pytest.raises(ConnectionError):
        ours.install()

    assert _files(folder) == ["browser-bin", "lib.so", "version.json"]
    assert _files(folder.parent) == [folder.name]


def test_replace_swaps_the_build_once_the_new_one_is_ready(launcher):
    fetcher, folder = _fetcher(launcher, ARCHIVE)
    fetcher.install()
    (folder / "old").write_text("")

    failing, _ = _fetcher(launcher, ARCHIVE, meanwhile=_connection_lost)
    with pytest.raises(ConnectionError):
        failing.install(replace=True)
    assert _files(folder) == ["browser-bin", "lib.so", "old", "version.json"]

    fetcher.install(replace=True)
    assert _files(folder) == ["browser-bin", "lib.so", "version.json"]
    assert _files(folder.parent) == [folder.name]


@pytest.mark.parametrize("failures,error,left", [
    # A virus scanner on Windows holds a file, of the new build and then of the old one.
    (2, PermissionError, ".old"),
    (1, KeyboardInterrupt, ""),
])
def test_a_replace_that_fails_at_the_swap_keeps_the_old_build(launcher, monkeypatch, failures, error, left):
    fetcher, folder = _fetcher(launcher, ARCHIVE)
    fetcher.install()
    (folder / "old").write_text("")
    rename, failed = Path.rename, []

    def failing(self, target):
        if Path(target) == folder and len(failed) < failures:
            failed.append(self)
            raise error
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", failing)
    with pytest.raises(error):
        fetcher.install(replace=True)

    # Back in its place, or beside it when even that fails.
    [kept] = folder.parent.iterdir()
    assert kept.name.endswith(left or folder.name)
    assert _files(kept) == ["browser-bin", "lib.so", "old", "version.json"]


def test_a_killed_install_is_not_an_install_and_is_removed_a_day_later(launcher):
    fetcher, folder = _fetcher(launcher, ARCHIVE)
    # Unpacked in place, as launchers did before, and beside it, as they do now.
    folder.mkdir(parents=True)
    (folder / "half").write_text("")
    data = {"version": "152.0.4", "build": "beta.30"}
    abandoned = _add(launcher, "official", ".abandoned", data)
    os.utime(abandoned, (time.time() - 25 * 3600,) * 2)
    running = _add(launcher, "official", ".running", data)
    assert launcher.multiversion.list_installed() == []

    fetcher.install()

    assert _files(folder) == ["browser-bin", "lib.so", "version.json"]
    assert _files(folder.parent) == [running.name, folder.name]
    assert [v.path for v in launcher.multiversion.list_installed()] == [folder]


@pytest.mark.parametrize("sha256,refused", [
    ({"browser.zip": hashlib.sha256(ARCHIVE).hexdigest()}, None),
    # The release file was replaced: GitHub names the new file's digest, which matches it.
    ({"browser.zip": "0" * 64}, "Checksum mismatch"),
    ({"another-system.zip": "0" * 64}, "carries no sha256 for browser.zip"),
    (None, "carries no sha256 for browser.zip"),
])
def test_the_paired_build_must_have_the_sha256_its_package_was_released_with(launcher, sha256, refused):
    pin = {"tag": "v152.0.4-beta.30", "repo": "o/r", "repo_name": "Official", "version": "152.0.4", "build": "beta.30"}
    launcher.pkgman.pins.own_file.write_text(json.dumps({**pin, "sha256": sha256} if sha256 else pin))
    fetcher, folder = _fetcher(launcher, ARCHIVE)
    if refused is None:
        fetcher.install()
        assert _files(folder) == ["browser-bin", "lib.so", "version.json"]
        return
    with pytest.raises(CorruptedDownload, match=refused):
        fetcher.install()
    assert launcher.multiversion.list_installed() == []


def test_a_build_the_package_is_not_paired_with_needs_no_pinned_sha256(launcher):
    launcher.pkgman.pins.own_file.write_text(json.dumps(
        {"tag": "v152.0.4-beta.31", "repo": "o/r", "repo_name": "Official", "version": "152.0.4", "build": "beta.31"}))
    fetcher, folder = _fetcher(launcher, ARCHIVE)
    fetcher.install()
    assert folder.is_dir()
