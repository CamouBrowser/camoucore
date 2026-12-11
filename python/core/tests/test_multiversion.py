"""A launcher's builds installed side by side (camoucore.launcher.multiversion):
the install scan and specifier lookup, removal bookkeeping, and the install
itself, in either archive layout."""

import hashlib
import io
import json
import zipfile

import pytest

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


@pytest.mark.parametrize("layout,files,expected", [
    # camoufox's zips hold the build's files at the root.
    ("flat", {"browser-bin": "x", "application.ini": "y"}, ["application.ini", "browser-bin"]),
    # camouwolf's hold one <name>-<version>-<build>/ directory: its contents are the install.
    ("one directory", {"top/browser-bin": "x", "top/lib.so": "y"}, ["browser-bin", "lib.so"]),
    # A macOS zip holding only the app bundle keeps it.
    ("app bundle", {"Browser.app/Contents/Info.plist": "x"}, ["Browser.app"]),
])
def test_install_puts_the_build_directly_in_its_folder(launcher, monkeypatch, capsys, layout, files, expected):
    archive = _zip(files)
    sha256 = hashlib.sha256(archive).hexdigest()
    selected = AvailableVersion(
        version=launcher.Version(build="beta.30", version="152.0.4"),
        url="https://example.invalid/browser.zip",
        is_prerelease=False,
        sha256=sha256,
    )

    class Fetcher(launcher.Fetcher):
        @staticmethod
        def download_file(file, url):
            file.write(archive)
            file.flush()
            return file

    fetcher = Fetcher(selected_version=selected)
    assert fetcher.install() is None

    folder = launcher.root / "browsers" / "official" / f"152.0.4-beta.30-{sha256[:8]}"
    assert sorted(p.name for p in folder.iterdir()) == sorted(expected + ["version.json"])
    assert json.loads((folder / "version.json").read_text())["sha256"] == sha256
    assert (launcher.root / ".0.5_FLAG").exists()
    if launcher.pkgman.os_name == "lin":
        profile = launcher.product.engine.linux_profile_dir.format(name=launcher.name)
        assert (launcher.root.parent / "home" / profile).is_dir()
    out = capsys.readouterr().out
    assert f"Extracting {launcher.product.title}: " in out
    assert f"{launcher.product.title} v152.0.4-beta.30 installed." in out
