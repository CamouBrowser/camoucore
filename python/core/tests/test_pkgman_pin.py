"""A released launcher runs the browser it was released with, and nothing else by default.

Each published package is stamped with `browser-pin.json` naming the browser
release built from the same sources (test_browser_pin.py: which pin is read).
These tests hold the places that decide which build is used -- the active
install at launch, the asset the fetcher accepts, and the explicit-choice
escape hatch -- to that pairing.
"""

import json
import os
import warnings

import pytest

from camoucore.launcher.pkgman import parse_semver
from launchers import NotInstalled

PIN = {
    "tag": "v156.0.1-beta.33",
    "repo": "owner/browser",
    "repo_name": "Official",
    "version": "156.0.1",
    "build": "beta.33",
}


def _setup(launcher, *, pin, installed, config):
    root = launcher.root
    root.mkdir()
    (root / ".0.5_FLAG").write_text("")
    (root / "repo_cache.json").write_text("{}")
    (root / "config.json").write_text(json.dumps(config))
    for spec in installed:
        version, build = spec.split("-", 1)
        d = root / "browsers" / "official" / spec
        d.mkdir(parents=True)
        (d / "version.json").write_text(json.dumps({"version": version, "build": build}))
    launcher.pins.own_file.write_text(json.dumps(pin))
    return root


def test_launch_uses_the_paired_build_even_when_another_is_marked_active(launcher):
    root = _setup(
        launcher, pin=PIN,
        installed=["156.0.1-beta.33", "157.0-beta.34"],
        config={"active_version": "browsers/official/157.0-beta.34"},
    )
    assert launcher.multiversion.get_active_path() == root / "browsers/official/156.0.1-beta.33"
    assert launcher.pkgman.installed_verstr() == "156.0.1-beta.33"


def test_the_paired_build_leaves_active_version_to_the_launcher_that_reads_it(launcher):
    # An old install of the launcher that has no pin shares this folder and
    # launches whatever active_version names (camoucore#101).
    theirs = "browsers/official/156.0.1-beta.33"
    pin = {**PIN, "version": "157.0", "build": "beta.34", "tag": "v157.0-beta.34"}
    root = _setup(
        launcher, pin=pin,
        installed=["156.0.1-beta.33", "157.0-beta.34"],
        config={"active_version": theirs},
    )
    mv = launcher.multiversion
    assert mv.get_active_path() == root / "browsers/official/157.0-beta.34"
    mv.set_active("browsers/official/157.0-beta.34")  # what an install does
    assert mv.load_config() == {"active_version": theirs}
    # The CLI still shows the build a launch uses.
    assert [v.relative_path for v in mv.list_installed() if v.is_active] == ["browsers/official/157.0-beta.34"]
    # Without a pin deciding, active_version does.
    mv.save_config({"channel": "official/stable"})
    mv.set_active(theirs)
    assert [v.relative_path for v in mv.list_installed() if v.is_active] == [theirs]


def test_a_newer_build_is_not_used_when_the_paired_one_is_missing(launcher):
    _setup(launcher, pin=PIN, installed=["157.0-beta.34"], config={})
    assert launcher.multiversion.get_active_path() is None
    with pytest.raises(NotInstalled, match="156.0.1-beta.33"):
        launcher.pkgman.installed_verstr()


def test_an_explicit_choice_is_kept_and_warned_about(launcher):
    root = _setup(
        launcher, pin=PIN,
        installed=["156.0.1-beta.33", "157.0-beta.34"],
        config={"channel": "official/stable", "active_version": "browsers/official/157.0-beta.34"},
    )
    assert launcher.multiversion.get_active_path() == root / "browsers/official/157.0-beta.34"
    with pytest.warns(RuntimeWarning, match="v156.0.1-beta.33"):
        assert launcher.pkgman.installed_verstr() == "157.0-beta.34"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        launcher.pkgman.installed_verstr()  # once per process, not per launch


def test_an_explicit_choice_of_the_paired_build_does_not_warn(launcher):
    _setup(
        launcher, pin=PIN, installed=["156.0.1-beta.33"],
        config={"pinned": "156.0.1-beta.33", "channel": "official/prerelease",
                "active_version": "browsers/official/156.0.1-beta.33"},
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert launcher.pkgman.installed_verstr() == "156.0.1-beta.33"


def test_without_a_pin_the_channel_logic_is_unchanged(launcher):
    root = _setup(
        launcher, pin={}, installed=["156.0.1-beta.33", "157.0-beta.34"],
        config={"active_version": "browsers/official/157.0-beta.34"},
    )
    assert launcher.multiversion.get_active_path() == root / "browsers/official/157.0-beta.34"


@pytest.mark.parametrize("config,accepts_newer", [({}, False), ({"channel": "official/stable"}, True)])
def test_the_fetcher_accepts_only_the_paired_asset_by_default(launcher, config, accepts_newer):
    _setup(launcher, pin=PIN, installed=[], config=config)
    fetcher = launcher.Fetcher.__new__(launcher.Fetcher)
    fetcher.repo_config = launcher.RepoConfig.get_default()
    fetcher.pattern = fetcher.repo_config.build_pattern(spoof_os="lin", spoof_arch="x86_64")
    fetcher.installed_sha256 = None
    fetcher.installed_created_at = None

    def asset(version, build):
        return {"name": f"{launcher.name}-{version}-{build}-lin.x86_64.zip",
                "browser_download_url": f"https://example.invalid/{version}-{build}.zip"}

    assert fetcher.check_asset(asset("156.0.1", "beta.33"), {"prerelease": True}) is not None
    newer = fetcher.check_asset(asset("157.0", "beta.34"), {"prerelease": False})
    assert (newer is not None) is accepts_newer


@pytest.mark.parametrize("raw,expected", [
    ("0.5.8", (0, 5, 8)),
    ("0.5.8b1", (0, 5, 8)),
    ("0.5.8rc2", (0, 5, 8)),
    ("0.5.8.dev3", (0, 5, 8)),
    ("0.5.8-beta.1", (0, 5, 8)),
    ("^0.5.0", (0, 5, 0)),
    ("1", (1, 0, 0)),
])
def test_prerelease_library_versions_parse_as_their_release(raw, expected):
    assert parse_semver(raw) == expected


def test_a_missing_paired_build_is_reported_as_not_installed_not_outdated(launcher):
    _setup(launcher, pin=PIN, installed=["157.0-beta.34"], config={})
    match = f"the browser this {launcher.name} release pairs with.*`{launcher.name} fetch`"
    with pytest.raises(NotInstalled, match=match):
        launcher.pkgman.browser_path(download_if_missing=False)


@pytest.mark.parametrize("old", [False, True], ids=["new-name", "old-name"])
@pytest.mark.parametrize("os_name", ["lin", "win", "mac"])
def test_the_selected_build_launches_its_engines_executable(launcher, monkeypatch, os_name, old):
    """`browser=` resolves the named install's executable, where its engine
    keeps it, under the launcher's name or, for a build made before a rename,
    its old name."""
    root = _setup(launcher, pin=PIN, installed=["152.0.4-beta.31"], config={})
    monkeypatch.setattr(launcher.pkgman, "os_name", os_name)
    build = root / "browsers" / "official" / "152.0.4-beta.31"
    product = launcher.product.alias_products[0] if old else launcher.product
    title, name = product.title, product.name
    executable = {
        "lin": {"firefox": f"{name}-bin", "chromium": name}[launcher.product.engine.name],
        "win": f"{name}.exe",
        "mac": f"{title}.app/Contents/MacOS/{name}",
    }[os_name]
    (build / executable).parent.mkdir(parents=True, exist_ok=True)
    (build / executable).write_text("")
    with pytest.warns(RuntimeWarning, match="selected explicitly"):
        resolved = launcher.pkgman.selected_launch_path("beta.31")
    expected = os.path.abspath(build / executable) if os_name == "mac" else str(build / executable)
    assert resolved == expected


def test_an_unknown_selected_build_names_the_list_command(launcher):
    _setup(launcher, pin=PIN, installed=["152.0.4-beta.31"], config={})
    with pytest.raises(ValueError, match=f"`{launcher.name} list`"):
        launcher.pkgman.selected_launch_path("beta.99")
