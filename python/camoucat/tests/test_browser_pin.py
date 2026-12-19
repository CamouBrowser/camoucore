"""A released library runs the browser it was released with, and nothing else by default.

Each published package is stamped with `browser-pin.json` naming the browser
release built from the same sources. Reading the pin, and the browser
repository's pin winning, are camoucore's (python/core/tests/test_browser_pin.py),
as are the launch and the fetcher held to it (test_pkgman_pin.py). These tests
hold this launcher's launch_options to the `browser` escape hatch.
"""

import json
import warnings

import pytest

from camoucore.camoucat import browser_pin, pkgman, utils
from camoucore.camoucat.exceptions import UnsupportedVersion

PIN = {
    "tag": "v156.0.1-beta.33",
    "repo": "daijro/camoucat",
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


# Where a build keeps its executable and application.ini on each OS.
BUILD_LAYOUTS = {
    "lin": ("camoucat-bin", "application.ini"),
    "mac": ("Camoucat.app/Contents/MacOS/camoucat", "Camoucat.app/Contents/Resources/application.ini"),
}


@pytest.fixture(params=sorted(BUILD_LAYOUTS))
def selected_build(request, tmp_path, monkeypatch):
    """The paired build is missing and another is installed; the launch's
    identity steps are stubbed so only build resolution is exercised."""
    root = _setup(tmp_path, monkeypatch, pin=PIN, installed=["152.0.4-beta.31"], config={})
    build = root / "browsers" / "official" / "152.0.4-beta.31"
    executable, ini = (build / part for part in BUILD_LAYOUTS[request.param])
    for path in (executable, ini):
        path.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("")
    ini.write_text("[App]\nVersion=152.0.4\n")
    monkeypatch.setattr(pkgman.PKGMAN, "os_name", request.param)
    monkeypatch.delenv("CAMOUCAT_EXECUTABLE_PATH", raising=False)

    def download(*_args, **_kwargs):
        raise AssertionError("resolved or downloaded the paired build despite `browser`")

    # The one way to the paired build: everything else runs for real.
    monkeypatch.setattr(pkgman.PKGMAN, "browser_path", download)

    seen = {}

    def from_fpgen(_fingerprint, ff_version, *_args, **_kwargs):
        seen["ff_version"] = ff_version
        return {}

    monkeypatch.setattr(utils, "generate_fingerprint", lambda *args, **kwargs: object())
    monkeypatch.setattr(utils, "from_fpgen", from_fpgen)
    for name in ("add_default_addons", "get_screen_cons", "fix_navigator_arch",
                 "follow_baseline_protection", "clamp_window_dimensions",
                 "set_media_devices_defaults"):
        monkeypatch.setattr(utils, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(utils, "_generate_random_font_subset", lambda *args, **kwargs: [])
    monkeypatch.setattr(utils, "draw_voice_config", lambda *args, **kwargs: {"voices": []})
    monkeypatch.setattr(utils, "validate_config", lambda _config, path: seen.setdefault("properties", path))
    def get_env_vars(_config, _os, path):
        seen["bundle"] = path
        return {}

    monkeypatch.setattr(utils, "get_env_vars", get_env_vars)
    return executable, seen


@pytest.mark.parametrize("specifier", ["152.0.4-beta.31", "official/beta.31", "beta.31"])
def test_the_browser_option_launches_the_selected_build(selected_build, specifier):
    """#843: `browser=` named an installed build, yet the launch fetched the paired one."""
    binary, seen = selected_build
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        options = utils.launch_options(
            browser=specifier, os="linux", canvas_noise=False, block_webgl=True,
            headless=True, i_know_what_im_doing=True,
        )

    assert options["executable_path"] == str(binary)
    assert seen["properties"] == seen["bundle"] == binary
    assert seen["ff_version"] == "152"
    assert any("selected explicitly" in str(w.message) for w in caught)


def test_the_browser_option_refuses_a_build_it_cannot_drive(selected_build, tmp_path):
    build = tmp_path / "cache" / "browsers" / "official" / "152.0.4-beta.31"
    (build / "version.json").write_text(json.dumps(
        {"version": "152.0.4", "build": "beta.31", "interface": pkgman.CONSTRAINTS.INTERFACE + 1}
    ))
    with pytest.raises(UnsupportedVersion, match="pip install -U camoucat"):
        utils.launch_options(browser="beta.31", os="linux", headless=True, i_know_what_im_doing=True)


def test_the_browser_option_refuses_an_executable_path_too(tmp_path, monkeypatch):
    monkeypatch.delenv("CAMOUCAT_EXECUTABLE_PATH", raising=False)
    with pytest.raises(ValueError, match="executable_path"):
        utils.launch_options(
            browser="beta.31", executable_path=str(tmp_path / "other"), os="linux", i_know_what_im_doing=True
        )


def test_the_browser_option_refuses_camoufox_executable_path_too(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMOUCAT_EXECUTABLE_PATH", str(tmp_path / "other"))
    with pytest.raises(ValueError, match="CAMOUCAT_EXECUTABLE_PATH"):
        utils.launch_options(browser="beta.31", os="linux", i_know_what_im_doing=True)


def test_a_named_executable_without_application_ini_raises(tmp_path, monkeypatch):
    """Its version is never borrowed from the installed release (#843)."""
    monkeypatch.setattr(utils, "installed_verstr", lambda: "156.0.1-beta.33")
    with pytest.raises(FileNotFoundError, match="application.ini"):
        utils.resolve_verstr(tmp_path / "camoucat-bin")


NODE = "CAMOU_HEADLESS_RENDER_NODE"
BOOT = "/dev/dri/renderD129"
X11, WAYLAND = {"DISPLAY": ":0"}, {"WAYLAND_DISPLAY": "wayland-0"}


@pytest.mark.parametrize("draws_on_gpu, gpu, env, expected", [
    (True, BOOT, {}, {NODE: BOOT}),
    (True, BOOT, {**X11, **WAYLAND}, {NODE: BOOT}),
    (True, BOOT, {**X11, NODE: "/dev/dri/renderD130"}, {NODE: "/dev/dri/renderD130"}),
    (True, BOOT, {**X11, NODE: ""}, {NODE: ""}),
    # A server or VM with no GPU draws in software, on Xvfb or with no display.
    (True, None, {}, {}),
    (True, None, X11, X11),
    # An older build ignores the name, and its WebGL is the display's.
    (False, BOOT, X11, X11),
    (False, BOOT, WAYLAND, WAYLAND),
])  # fmt: skip
def test_launch_options_alone_names_the_headless_gpu(
    selected_build, monkeypatch, tmp_path, draws_on_gpu, gpu, env, expected
):
    """A caller that launches with launch_options() itself (Playwright's launch(), a Pro lease, camoufox-parity)
    got no GPU for a headless launch: only NewBrowser picked one, and the browser drew in software. So did any
    headless launch from a desktop, whose display kept the browser off the GPU."""
    monkeypatch.setattr(utils, "_host_os_key", lambda: "lin")
    monkeypatch.setattr(utils, "_draws_headless_on_gpu", lambda path: draws_on_gpu)
    monkeypatch.setattr(utils, "headless_render_node", lambda selector: gpu)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        options = utils.launch_options(browser="beta.31", os="linux", canvas_noise=False, block_webgl=True,
                                       headless=True, i_know_what_im_doing=True, env={"HOME": str(tmp_path), **env})
    assert {k: v for k, v in options["env"].items() if k in (NODE, *X11, *WAYLAND)} == expected


def test_an_older_build_on_a_display_refuses_a_named_gpu(selected_build, monkeypatch, tmp_path):
    """It would draw on the display's card and say nothing."""
    monkeypatch.setattr(utils, "_host_os_key", lambda: "lin")
    monkeypatch.setattr(utils, "_draws_headless_on_gpu", lambda path: False)
    with pytest.raises(ValueError, match="not on a GPU you name"):
        utils.launch_options(browser="beta.31", os="linux", headless=True, i_know_what_im_doing=True,
                             env={"HOME": str(tmp_path), **X11, NODE: BOOT})
