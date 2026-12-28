"""Regression coverage for raising the supported browser floor.

Raising ``CONSTRAINTS.MIN_VERSION`` is how a launcher forces an existing
install to upgrade when it can no longer talk to the old browser. That path
had been dead since the floor was dropped to ``alpha.1``, and it hid a bug:
``<launcher>_path`` probed ``<cache>/version.json``, which only the
pre-multiversion flat layout ever wrote, so a below-floor versioned install
raised ``FileNotFoundError`` instead of falling through to a fetch.
"""

import json

import pytest

from camoucore.exceptions import UnsupportedVersion
from camoucore.launcher.pkgman import parse_semver
from launchers import NotInstalled


def _install(launcher, monkeypatch, layout, build, floor):
    """Build an install dir in the given layout and point the launcher at it."""
    root = launcher.root
    root.mkdir()
    (root / ".0.5_FLAG").write_text("")
    (root / "repo_cache.json").write_text("{}")

    if layout == "versioned":
        relative = f"browsers/official/152.0.4-{build}"
        (root / "config.json").write_text(json.dumps({"active_version": relative}))
        version_dir = root / relative
        version_dir.mkdir(parents=True)
    else:
        (root / "config.json").write_text("{}")
        version_dir = root
    (version_dir / "version.json").write_text(
        json.dumps({"version": "152.0.4", "build": build})
    )

    monkeypatch.setattr(launcher.pkgman, "version_min", launcher.Version(build=floor))
    return root


@pytest.mark.parametrize("layout", ["versioned", "legacy"])
def test_below_floor_install_is_reported_as_outdated(launcher, monkeypatch, layout):
    """A build under the floor must report as outdated, never as missing."""
    _install(launcher, monkeypatch, layout, build="beta.29", floor="beta.30")

    with pytest.raises(UnsupportedVersion):
        launcher.pkgman.browser_path(download_if_missing=False)


def test_at_floor_install_is_kept(launcher, monkeypatch):
    """A build at the floor is still served."""
    root = _install(launcher, monkeypatch, "versioned", build="beta.30", floor="beta.30")

    resolved = launcher.pkgman.browser_path(download_if_missing=False)

    assert resolved == root / "browsers/official/152.0.4-beta.30"


def _stub_fetch(launcher, monkeypatch):
    """Have a download install beta.30, and record that it did."""
    root = launcher.root
    installed = []

    class StubFetcher:
        def install(self):
            installed.append(True)
            relative = "browsers/official/152.0.4-beta.30"
            version_dir = root / relative
            version_dir.mkdir(parents=True)
            (version_dir / "version.json").write_text(
                json.dumps({"version": "152.0.4", "build": "beta.30"})
            )
            (root / "config.json").write_text(json.dumps({"active_version": relative}))

    monkeypatch.setattr(launcher.pkgman, "new_fetcher", StubFetcher)
    return installed


def test_below_floor_install_triggers_a_fetch(launcher, monkeypatch):
    """The default path upgrades the install instead of raising."""
    root = _install(launcher, monkeypatch, "versioned", build="beta.29", floor="beta.30")
    installed = _stub_fetch(launcher, monkeypatch)

    resolved = launcher.pkgman.browser_path()

    assert installed == [True]
    assert resolved == root / "browsers/official/152.0.4-beta.30"


def test_a_folder_without_a_browser_is_not_installed_and_a_launch_keeps_its_files(launcher, monkeypatch):
    """Launches by an explicit executable path leave files here, and no install flag."""
    profile = launcher.root / "pro" / "profiles" / "mine" / "cookies.sqlite"
    profile.parent.mkdir(parents=True)
    profile.write_text("mine")

    with pytest.raises(NotInstalled):
        launcher.pkgman.browser_path(download_if_missing=False)
    assert profile.read_text() == "mine"

    installed = _stub_fetch(launcher, monkeypatch)
    launcher.pkgman.browser_path()
    assert installed == [True]
    assert profile.read_text() == "mine"


@pytest.mark.parametrize("key", ["build", "release", "tag"])
def test_a_flat_install_is_outdated_whatever_its_build_and_a_launch_keeps_it(launcher, monkeypatch, key):
    """The layout from before builds were installed side by side. Its version is
    not read by installed_verstr(), so launching it would only fail later."""
    launcher.root.mkdir()
    old = launcher.root / "version.json"
    old.write_text(json.dumps({"version": "152.0.4", key: "beta.30"}))

    with pytest.raises(UnsupportedVersion, match="outdated"):
        launcher.pkgman.browser_path(download_if_missing=False)

    installed = _stub_fetch(launcher, monkeypatch)
    assert launcher.pkgman.browser_path() == launcher.root / "browsers/official/152.0.4-beta.30"
    assert installed == [True]
    assert old.exists()


def test_unsatisfiable_floor_reports_instead_of_recursing(launcher, monkeypatch):
    """A floor no published build satisfies must report, not spin.

    install() is a no-op when the newest release is already installed, so the
    old `return <launcher>_path()` tail recursed ~1000 times -- each iteration
    firing another GitHub API call, which exhausts the unauthenticated rate
    limit long before the RecursionError lands. That is the state a library
    published ahead of its browser release puts every user in.
    """
    _install(launcher, monkeypatch, "versioned", build="beta.29", floor="beta.30")
    attempts = []

    class StubFetcher:
        def install(self):
            attempts.append(True)  # newest published build is still below the floor

    monkeypatch.setattr(launcher.pkgman, "new_fetcher", StubFetcher)

    with pytest.raises(UnsupportedVersion, match=rf"No available {launcher.product.title} build"):
        launcher.pkgman.browser_path()

    assert attempts == [True], "should fetch once, not spin"


class TestConditionalFloor:
    """The browser floor is keyed on the resolved Playwright, not fixed.

    A flat floor can only speak about the browser, so to be safe it has to
    assume the worst Playwright and re-download for everyone -- and it makes
    the library unusable until the matching browser release exists. Keyed on
    Playwright, only the pairing that actually breaks gets moved. (The test
    launcher's floor is camoufox's: from Playwright 1.61, beta.30.)
    """

    @staticmethod
    def _with_playwright(launcher, monkeypatch, version):
        parsed = parse_semver(version) if version else None
        monkeypatch.setattr(launcher.pkgman, "resolved_playwright_version", lambda: parsed)

    @pytest.mark.parametrize("version", ["1.53.0", "1.60.0"])
    def test_old_playwright_leaves_older_builds_alone(self, launcher, monkeypatch, version):
        """<1.61 never sends the fields beta.29 rejects, so nothing must move."""
        self._with_playwright(launcher, monkeypatch, version)
        assert launcher.pkgman.effective_version_min() == launcher.Version(build="alpha.1")

    @pytest.mark.parametrize("version", ["1.61.0", "1.62.0"])
    def test_new_playwright_raises_the_floor(self, launcher, monkeypatch, version):
        self._with_playwright(launcher, monkeypatch, version)
        assert launcher.pkgman.effective_version_min() == launcher.Version(build="beta.30")

    def test_unreadable_playwright_falls_back_permissive(self, launcher, monkeypatch):
        """A spurious forced re-download is worse than leaving a working install."""
        self._with_playwright(launcher, monkeypatch, None)
        assert launcher.pkgman.effective_version_min() == launcher.Version(build="alpha.1")

    def test_old_playwright_keeps_a_below_floor_install(self, launcher, monkeypatch):
        _install(launcher, monkeypatch, "versioned", build="beta.29", floor="alpha.1")
        self._with_playwright(launcher, monkeypatch, "1.60.0")

        resolved = launcher.pkgman.browser_path(download_if_missing=False)

        assert resolved.name == "152.0.4-beta.29"

    def test_new_playwright_moves_a_below_floor_install(self, launcher, monkeypatch):
        _install(launcher, monkeypatch, "versioned", build="beta.29", floor="alpha.1")
        self._with_playwright(launcher, monkeypatch, "1.62.0")

        with pytest.raises(UnsupportedVersion):
            launcher.pkgman.browser_path(download_if_missing=False)

    def test_version_is_supported_reads_the_floor(self, launcher, monkeypatch):
        self._with_playwright(launcher, monkeypatch, "1.62.0")
        assert not launcher.Version(build="beta.29").is_supported()
        assert launcher.Version(build="beta.30").is_supported()
