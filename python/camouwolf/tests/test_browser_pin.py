"""A released library runs the browser it was released with, and nothing else by default.

Each published package is stamped with `browser-pin.json` naming the browser
release built from the same sources. Reading the pin, and the browser
repository's pin winning, are camoucore's (python/core/tests/test_browser_pin.py),
as are the launch and the fetcher held to it (test_pkgman_pin.py). These tests
hold this launcher's launch_options to the `browser` escape hatch.
"""

import json
import warnings
from pathlib import Path

import pytest

from camoucore.camouwolf import DefaultAddons, browser_pin, pkgman, utils
from camoucore.camouwolf.exceptions import UnsupportedVersion

PIN = {
    "tag": "v156.0.1-beta.33",
    "repo": "CamouBrowser/camouwolf",
    "repo_name": "Official",
    "version": "156.0.1",
    "build": "beta.33",
}


def _setup(tmp_path, monkeypatch, *, pin, installed, config):
    root = tmp_path / "cache"
    root.mkdir()
    (root / ".0.5_FLAG").write_text("")
    (root / "repo_cache.json").write_text("{}")
    (root / "config.json").write_text(json.dumps(config))
    for spec in installed:
        version, build = spec.split("-", 1)
        d = root / "browsers" / "official" / spec
        d.mkdir(parents=True)
        (d / "version.json").write_text(json.dumps({"version": version, "build": build}))
    pin_file = tmp_path / "browser-pin.json"
    pin_file.write_text(json.dumps(pin))
    monkeypatch.setattr(browser_pin.PINS, "own_file", pin_file)
    monkeypatch.setattr(browser_pin.PINS, "warned", False)
    monkeypatch.setattr(pkgman.PKGMAN, "install_dir", root)
    return root


def test_the_checked_in_pin_is_empty():
    """main pins nothing; only the release workflow writes a real pin."""
    assert json.loads(browser_pin.PIN_FILE.read_text()) == {}


# Where a build keeps its executable and version.json on each OS.
BUILD_LAYOUTS = {
    "lin": ("camouwolf", "version.json"),
    "mac": ("Camouwolf.app/Contents/MacOS/camouwolf", "Camouwolf.app/Contents/Resources/version.json"),
}


@pytest.fixture(params=sorted(BUILD_LAYOUTS))
def selected_build(request, tmp_path, monkeypatch):
    """The paired build is missing and another is installed; only build
    resolution is exercised."""
    root = _setup(tmp_path, monkeypatch, pin=PIN, installed=["152.0.4-beta.31"], config={})
    build = root / "browsers" / "official" / "152.0.4-beta.31"
    executable, version_file = (build / part for part in BUILD_LAYOUTS[request.param])
    for path in (executable, version_file):
        path.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("")
    version_file.write_text(json.dumps({"version": "152.0.4", "build": "beta.31"}))
    monkeypatch.setattr(pkgman.PKGMAN, "os_name", request.param)
    monkeypatch.delenv("CAMOUWOLF_EXECUTABLE_PATH", raising=False)

    def download(*_args, **_kwargs):
        raise AssertionError("resolved or downloaded the paired build despite `browser`")

    # The one way to the paired build: everything else runs for real.
    monkeypatch.setattr(pkgman.PKGMAN, "browser_path", download)

    seen = {}
    real_validate, real_env = utils.validate_config, utils.get_env_vars

    def validate_config(config, path=None):
        seen["properties"] = Path(path)
        return real_validate(config, path=path)

    def get_env_vars(config, target_os, path=None):
        seen["bundle"] = Path(path)
        return real_env(config, target_os, path=path)

    monkeypatch.setattr(utils, "validate_config", validate_config)
    monkeypatch.setattr(utils, "get_env_vars", get_env_vars)
    return executable, seen


@pytest.mark.parametrize("specifier", ["152.0.4-beta.31", "official/beta.31", "beta.31"])
def test_the_browser_option_launches_the_selected_build(selected_build, specifier):
    """#843: `browser=` named an installed build, yet the launch fetched the paired one."""
    binary, seen = selected_build
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        options = utils.launch_options(
            browser=specifier, os="linux", exclude_addons=[DefaultAddons.UBO],
            headless=True, i_know_what_im_doing=True,
        )

    assert options["executable_path"] == str(binary)
    assert seen["properties"] == seen["bundle"] == binary
    assert "Chrome/152.0.0.0" in utils.launch_config(options)["navigator.userAgent"]
    assert any("selected explicitly" in str(w.message) for w in caught)


def test_the_browser_option_refuses_a_build_it_cannot_drive(selected_build, tmp_path):
    build = tmp_path / "cache" / "browsers" / "official" / "152.0.4-beta.31"
    (build / "version.json").write_text(json.dumps(
        {"version": "152.0.4", "build": "beta.31", "interface": pkgman.CONSTRAINTS.INTERFACE + 1}
    ))
    with pytest.raises(UnsupportedVersion, match="pip install -U camouwolf"):
        utils.launch_options(
            browser="beta.31", os="linux", headless=True, exclude_addons=[DefaultAddons.UBO],
            i_know_what_im_doing=True,
        )


def test_the_browser_option_refuses_an_executable_path_too(tmp_path, monkeypatch):
    monkeypatch.delenv("CAMOUWOLF_EXECUTABLE_PATH", raising=False)
    with pytest.raises(ValueError, match="executable_path"):
        utils.launch_options(
            browser="beta.31", executable_path=str(tmp_path / "other"), os="linux", i_know_what_im_doing=True
        )


def test_the_browser_option_refuses_camouwolf_executable_path_too(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMOUWOLF_EXECUTABLE_PATH", str(tmp_path / "other"))
    with pytest.raises(ValueError, match="CAMOUWOLF_EXECUTABLE_PATH"):
        utils.launch_options(browser="beta.31", os="linux", i_know_what_im_doing=True)


def test_a_named_executable_that_states_no_version_raises(tmp_path, monkeypatch):
    """Its version is never borrowed from the installed release."""
    monkeypatch.setattr(utils, "installed_verstr", lambda: "156.0.1-beta.33")
    binary = tmp_path / "camouwolf"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    with pytest.raises(ValueError, match="states no Chromium version"):
        utils.resolve_version(binary)
