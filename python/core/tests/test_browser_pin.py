"""Which pin a launcher reads, and what it warns once it is paired with
another build. A launcher's own tests hold the launch and the fetcher to the
pin (python/<launcher>/tests/test_browser_pin.py)."""

import json
import sys
import warnings

import pytest

from camoucore import CHROMIUM, FIREFOX, Product
from camoucore.launcher.browser_pin import BrowserPins, read_pin

PIN = {
    "tag": "v156.0.1-beta.33",
    "repo": "owner/browser",
    "repo_name": "Official",
    "version": "156.0.1",
    "build": "beta.33",
}


@pytest.fixture(params=[('camoutestfox', FIREFOX), ('camoutestwolf', CHROMIUM)], ids=['firefox', 'chromium'])
def pins(request, tmp_path):
    name, engine = request.param
    package = tmp_path / name
    package.mkdir()
    configs = []
    product = Product(name, name.title(), engine, package=package, aliases=(f"{name}alias",))
    pins = BrowserPins(product, lambda: configs[-1])
    pins.configs = configs  # type: ignore[attr-defined]
    return pins


@pytest.mark.parametrize("content", ["{}", '{"tag": null}', "", "not json"])
def test_an_empty_or_missing_pin_pins_nothing(tmp_path, content):
    f = tmp_path / "browser-pin.json"
    f.write_text(content)
    assert read_pin(f) is None
    assert read_pin(tmp_path / "absent.json") is None


def test_the_launchers_own_pin_is_beside_its_modules(pins):
    assert pins.own_file == pins.product.package / "browser-pin.json"
    name = pins.product.name
    assert pins.wrapper_packages == (f"{name}_pin", f"{name}alias_pin")


def _driver_pin(pins, pin):
    """The driver's own pin, and no `<name>_pin` package importable."""
    pins.own_file.write_text(json.dumps(pin))
    return pins.own_file


def _install_wrapper_pin(pins, tmp_path, monkeypatch, pin, name=None):
    """Installs a fake browser-repository `<name>_pin` package carrying `pin`:
    the launcher's own name's, or `name`'s."""
    site = tmp_path / "site-packages"
    wrapper_pin = f"{name}_pin" if name else pins.wrapper_packages[0]
    package = site / wrapper_pin
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "browser-pin.json").write_text(json.dumps(pin))
    monkeypatch.syspath_prepend(str(site))
    # Recorded as absent, so monkeypatch's undo drops the import this test makes.
    monkeypatch.setitem(sys.modules, wrapper_pin, None)
    del sys.modules[wrapper_pin]
    return package / "browser-pin.json"


def test_without_the_browser_repositorys_package_the_drivers_own_pin_is_read(pins):
    own = _driver_pin(pins, PIN)
    assert pins.pin_file() == own
    assert pins.load_pin().tag == PIN["tag"]


def test_the_browser_repositorys_pin_wins_over_the_drivers(pins, tmp_path, monkeypatch):
    _driver_pin(pins, PIN)
    wrapper = _install_wrapper_pin(pins, tmp_path, monkeypatch, {**PIN, "tag": "v156.0.1-beta.40", "build": "beta.40"})
    assert pins.pin_file() == wrapper
    pin = pins.load_pin()
    assert (pin.tag, pin.build) == ("v156.0.1-beta.40", "beta.40")


def test_a_wrapper_published_under_an_alias_ships_the_pin_that_wins(pins, tmp_path, monkeypatch):
    _driver_pin(pins, PIN)
    alias = pins.product.aliases[0]
    wrapper = _install_wrapper_pin(pins, tmp_path, monkeypatch, {**PIN, "tag": "v156.0.1-beta.40"}, name=alias)
    assert pins.pin_file() == wrapper
    assert pins.load_pin().tag == "v156.0.1-beta.40"


def test_the_launchers_own_names_wrapper_comes_before_an_aliass(pins, tmp_path, monkeypatch):
    _driver_pin(pins, {})
    _install_wrapper_pin(pins, tmp_path / "alias", monkeypatch, {**PIN, "tag": "v1-alias"}, name=pins.product.aliases[0])
    own_name = _install_wrapper_pin(pins, tmp_path / "own", monkeypatch, {**PIN, "tag": "v1-own"})
    assert pins.pin_file() == own_name


def test_a_stamped_alias_pin_wins_over_an_empty_one_under_the_launchers_name(pins, tmp_path, monkeypatch):
    _driver_pin(pins, {})
    alias = _install_wrapper_pin(pins, tmp_path / "alias", monkeypatch, PIN, name=pins.product.aliases[0])
    _install_wrapper_pin(pins, tmp_path / "own", monkeypatch, {})
    assert pins.pin_file() == alias


def test_a_browser_repository_package_without_a_pin_file_falls_back_to_the_drivers(pins, tmp_path, monkeypatch):
    own = _driver_pin(pins, PIN)
    _install_wrapper_pin(pins, tmp_path, monkeypatch, PIN).unlink()
    assert pins.pin_file() == own


def test_an_empty_browser_repository_pin_does_not_hide_the_drivers(pins, tmp_path, monkeypatch):
    """A browser-repository checkout's `{}` pin, first on sys.path because
    `python -m <launcher>` ran from the checkout, left a stamped driver
    unpinned, so `fetch` installed the stable channel's build (camoufox#1186)."""
    own = _driver_pin(pins, {**PIN, "tag": "v156.0.1-beta.40", "build": "beta.40"})
    _install_wrapper_pin(pins, tmp_path, monkeypatch, {})
    assert pins.pin_file() == own
    assert pins.load_pin().tag == "v156.0.1-beta.40"
    pins.configs.append({})
    assert pins.effective_pin().tag == "v156.0.1-beta.40"


def test_an_empty_pin_everywhere_pins_nothing(pins, tmp_path, monkeypatch):
    _driver_pin(pins, {})
    _install_wrapper_pin(pins, tmp_path, monkeypatch, {})
    assert pins.load_pin() is None


@pytest.mark.parametrize("config,pinned", [
    ({}, True), ({"channel": "official/stable"}, False), ({"pinned": "157.0-beta.34"}, False),
])
def test_an_explicit_choice_unpins(pins, config, pinned):
    _driver_pin(pins, PIN)
    pins.configs.append(config)
    assert (pins.effective_pin() is not None) is pinned
    assert (pins.effective_pin(config) is not None) is pinned


def test_an_unpaired_build_is_warned_about_once_in_the_launchers_words(pins):
    _driver_pin(pins, PIN)
    name = pins.product.name
    with pytest.warns(RuntimeWarning) as caught:
        pins.warn_if_unpaired("Official", "157.0", "beta.34")
    assert str(caught[0].message) == (
        "Launching official 157.0-beta.34, which you selected explicitly. "
        f"This {name} release was built and tested with official 156.0.1-beta.33 "
        "(v156.0.1-beta.33); other builds may not be compatible. "
        f"Run `{name} set --release` to go back to the paired build."
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        pins.warn_if_unpaired("Official", "157.0", "beta.34")


def test_the_paired_build_is_not_warned_about(pins):
    _driver_pin(pins, PIN)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        pins.warn_if_unpaired("official", "156.0.1", "beta.33")
