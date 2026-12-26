"""A browser declares the interface it speaks; the launcher refuses one it cannot drive.

Every browser release carries `interface` in its manifest.json, taken from the
launcher's CONSTRAINTS.INTERFACE in the tree it was built from, and the number
rises only when a browser change would break released libraries. camoucat#835
is what happens without it: a library that accepts every build name downloads
a browser it cannot launch. These tests hold the three places that consult it
-- choosing an asset to download, listing versions for `<launcher> sync`, and
the active install at launch -- to the range the launcher supports.
"""

import json
import warnings

import pytest
import requests

from camoucore.exceptions import UnsupportedVersion
from launchers import API


@pytest.fixture
def manifests(monkeypatch, launcher):
    """Serve manifest.json bodies (and API pages) by URL, and record which were fetched."""
    served, fetched = {}, []

    class Response:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    def get(url, **_kwargs):
        fetched.append(url)
        return Response(served[url])

    monkeypatch.setattr(requests, "get", get)
    return served, fetched


def _release(launcher, tag, build, manifest=None, served=None):
    assets = [{"name": f"{launcher.name}-156.0.1-{build}-lin.x86_64.zip",
               "browser_download_url": f"https://example.invalid/{tag}/browser.zip"}]
    if manifest is not None:
        url = f"https://example.invalid/{tag}/manifest.json"
        served[url] = manifest
        assets.append({"name": "manifest.json", "id": tag, "browser_download_url": url})
    return {"tag_name": tag, "prerelease": False, "assets": assets}


def test_a_release_without_a_manifest_is_interface_1_and_fetches_nothing(launcher, manifests):
    _, fetched = manifests
    assert launcher.pkgman.release_interface(_release(launcher, "v156.0.1-beta.31", "beta.31")) == 1
    assert fetched == []


def test_a_manifest_without_the_field_is_interface_1(launcher, manifests):
    served, _ = manifests
    release = _release(launcher, "v156.0.1-beta.33", "beta.33", {"schema": 1}, served)
    assert launcher.pkgman.release_interface(release) == 1


def test_a_manifest_is_read_once_per_process(launcher, manifests):
    served, fetched = manifests
    release = _release(launcher, "v156.0.1-beta.33", "beta.33", {"interface": 1}, served)
    launcher.pkgman.release_interface(release)
    launcher.pkgman.release_interface(release)
    assert len(fetched) == 1


def _fetcher(launcher):
    fetcher = launcher.Fetcher.__new__(launcher.Fetcher)
    fetcher.repo_config = launcher.RepoConfig.get_default()
    fetcher.pattern = fetcher.repo_config.build_pattern(spoof_os="lin", spoof_arch="x86_64")
    fetcher.installed_sha256 = None
    fetcher.installed_created_at = None
    return fetcher


def test_the_fetcher_skips_a_browser_this_library_cannot_drive(launcher, manifests, capsys):
    served, _ = manifests
    interface = launcher.constraints.INTERFACE
    fetcher = _fetcher(launcher)

    newer = _release(launcher, "v156.0.1-beta.40", "beta.40", {"interface": interface + 1}, served)
    current = _release(launcher, "v156.0.1-beta.39", "beta.39", {"interface": interface}, served)

    assert fetcher.check_asset(newer["assets"][0], newer) is None
    assert f"needs a newer {launcher.name} package" in capsys.readouterr().out
    assert fetcher.check_asset(current["assets"][0], current) is not None
    assert fetcher.installed_interface == interface


def test_sync_lists_only_browsers_this_library_can_drive(launcher, manifests):
    served, _ = manifests
    interface = launcher.constraints.INTERFACE
    served[API] = [
        _release(launcher, "v156.0.1-beta.40", "beta.40", {"interface": interface + 1}, served),
        _release(launcher, "v156.0.1-beta.39", "beta.39", {"interface": interface}, served),
        _release(launcher, "v156.0.1-beta.31", "beta.31"),
    ]

    versions = launcher.pkgman.list_available_versions(spoof_os="lin", spoof_arch="x86_64")

    assert [v.version.build for v in versions] == ["beta.39", "beta.31"]
    assert [v.interface for v in versions] == [interface, 1]


def test_a_checksum_beside_the_package_is_not_a_package(launcher, manifests):
    # Camouwolf 158.0.8127.36-1 ships <package>.zip.sha256 beside each package; the fetcher took
    # the 107-byte checksum for the browser and failed to unzip it.
    served, _ = manifests
    release = _release(launcher, "v156.0.1-beta.39", "beta.39")
    package = release["assets"][0]
    checksum = {"name": package["name"] + ".sha256",
                "browser_download_url": "https://example.invalid/v156.0.1-beta.39/browser.zip.sha256"}
    release["assets"] = [package, checksum]
    served[API] = [release]

    fetcher = _fetcher(launcher)
    assert fetcher.check_asset(checksum, release) is None
    assert fetcher.check_asset(package, release) is not None
    versions = launcher.pkgman.list_available_versions(spoof_os="lin", spoof_arch="x86_64")
    assert [v.url for v in versions] == [package["browser_download_url"]]


def _active_install(launcher, interface):
    root = launcher.root
    relative = "browsers/official/156.0.1-beta.40"
    (root / relative).mkdir(parents=True)
    (root / ".0.5_FLAG").write_text("")
    (root / "config.json").write_text(json.dumps({"active_version": relative}))
    metadata = {"version": "156.0.1", "build": "beta.40"}
    if interface is not None:
        metadata["interface"] = interface
    (root / relative / "version.json").write_text(json.dumps(metadata))
    return root / relative


def test_launch_refuses_an_installed_browser_this_library_cannot_drive(launcher):
    _active_install(launcher, launcher.constraints.INTERFACE + 1)
    with pytest.raises(UnsupportedVersion, match=f"pip install -U {launcher.name}"):
        launcher.pkgman.browser_path()


@pytest.mark.parametrize("interface", [None, "current"])
def test_launch_keeps_a_browser_it_can_drive(launcher, interface):
    """An install recorded before version.json carried the field is interface 1."""
    path = _active_install(launcher, launcher.constraints.INTERFACE if interface else None)
    assert launcher.pkgman.browser_path(download_if_missing=False) == path


def _synced(launcher, incompatible):
    launcher.root.mkdir(exist_ok=True)
    cache = {"repos": [], "incompatible": incompatible}
    (launcher.root / "repo_cache.json").write_text(json.dumps(cache))


def test_a_launch_warns_once_when_sync_found_a_browser_needing_an_upgrade(launcher):
    newer = launcher.constraints.INTERFACE + 1
    _synced(launcher, [
        {"repo": "Official", "version": "156.0.1", "build": "beta.40", "interface": newer},
        {"repo": "Official", "version": "156.0.1", "build": "beta.41", "interface": newer},
    ])
    match = rf"v156\.0\.1-beta\.41 needs a newer {launcher.name} package.*pip install -U {launcher.name}"
    with pytest.warns(RuntimeWarning, match=match):
        launcher.pkgman.warn_if_package_outdated()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        launcher.pkgman.warn_if_package_outdated()  # once per process, not per launch


def test_no_warning_when_every_synced_browser_is_drivable(launcher):
    _synced(launcher, [])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        launcher.pkgman.warn_if_package_outdated()
