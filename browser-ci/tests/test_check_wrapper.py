"""The wrapper check's pin rule follows camoucore's browser_pin.pin_file, and
it checks an alias's wrapper against the launcher's modules."""

import importlib
import json
import sys

import pytest

from camou_browser_ci.check_wrapper import (RENAMED, any_later_release, dependencies, expected_pin_file, pin_names_build,
                                            public_modules, same_pin)

STAMPED = {"tag": "v159.0-beta.44", "repo": "daijro/camoucat", "repo_name": "official",
           "version": "159.0", "build": "beta.44"}


def write(path, data):
    path.write_text(json.dumps(data))
    return path


def test_a_pin_names_a_build_only_with_a_tag(tmp_path):
    assert pin_names_build(write(tmp_path / "stamped.json", STAMPED))
    assert not pin_names_build(write(tmp_path / "empty.json", {}))
    assert not pin_names_build(tmp_path / "missing.json")
    assert not pin_names_build(write(tmp_path / "list.json", []))


@pytest.mark.parametrize(("wrapper", "driver", "reads"), [
    (STAMPED, STAMPED, "wrapper"),
    (STAMPED, {}, "wrapper"),
    ({}, {}, "wrapper"),
    # The repository's unstamped copy does not hide the driver's pin
    # (camoucat#1186 failed its wrapper check after camoucore#35).
    ({}, STAMPED, "driver"),
])
def test_the_launcher_reads_the_wrappers_pin_when_it_names_a_build(tmp_path, wrapper, driver, reads):
    paths = {"wrapper": write(tmp_path / "wrapper.json", wrapper), "driver": write(tmp_path / "driver.json", driver)}
    assert expected_pin_file(paths["wrapper"], paths["driver"]) == paths[reads]


def test_the_pin_read_may_be_another_of_the_launchers_names(tmp_path):
    """With the camoufox and camoucat wrappers in one environment, the launcher
    reads camoufox_pin; checking the camoucat wrapper, its pin is the same."""
    (tmp_path / "camoufox_pin").mkdir()
    (tmp_path / "camoucat_pin").mkdir()
    read = write(tmp_path / "camoufox_pin" / "browser-pin.json", STAMPED)
    ours = write(tmp_path / "camoucat_pin" / "browser-pin.json", STAMPED)
    assert same_pin(read, ours)
    assert not same_pin(read, write(tmp_path / "other.json", {**STAMPED, "tag": "v159.0-beta.45"}))
    assert not same_pin(read, tmp_path / "missing.json")


def test_an_alias_is_checked_against_the_launchers_modules(tmp_path, monkeypatch):
    """camoucore.camoucat holds only __init__ and __main__; every other module
    is camoucore.camoufox's, found through its __version__."""
    core = tmp_path / "fakecore"
    for rel in ("__init__.py", "launcher/__init__.py", "launcher/__version__.py", "launcher/utils.py",
                "launcher/_private.py", "launcher/__main__.py", "alias/__main__.py"):
        (core / rel).parent.mkdir(parents=True, exist_ok=True)
        (core / rel).write_text("")
    (core / "alias" / "__init__.py").write_text(
        "import sys\nimport fakecore.launcher.__version__ as v\nsys.modules[__name__ + '.__version__'] = v\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        launcher = importlib.import_module("fakecore.launcher")
        alias = importlib.import_module("fakecore.alias")
        assert public_modules(launcher) == public_modules(alias) == ["__version__", "utils"]
    finally:
        for name in [m for m in sys.modules if m.startswith("fakecore")]:
            del sys.modules[name]


@pytest.mark.parametrize("stderr, count", [
    # camoucore.launcher.alias in Python, and its npm twin.
    ("camoucore/camoufox/__init__.py:6: FutureWarning: Camoufox is now Camoucat. Install the", 1),
    ("(node:12) [CAMOUFOX_RENAMED] DeprecationWarning: Camoufox is now Camoucat. Install the", 1),
    ("Usage: camoucat [OPTIONS] COMMAND [ARGS]...", 0),
])
def test_the_rename_warning_is_counted_in_either_language(stderr, count):
    assert len(RENAMED.findall(stderr)) == count


@pytest.mark.parametrize("requires", [
    # setuptools
    ["camoucat==0.7.1", 'camoucat[geoip]==0.7.1; extra == "geoip"'],
    # poetry
    ["camoucat (==0.7.1)", 'camoucat[geoip] (==0.7.1) ; extra == "geoip"'],
])
def test_an_extras_requirement_is_not_a_dependency(requires):
    assert dependencies(requires) == ["camoucat==0.7.1"]


@pytest.mark.parametrize(("requires", "ok"), [
    (["camoucat>=0.5.10"], True),
    # npm's {"camoucat": ">=0.5.10"}, as the check writes it.
    (["camoucat>=0.5.10-beta.1"], True),
    # Held at one release, an old name's wrapper has to be published with every one.
    (["camoucat==0.5.10"], False),
    (["camoucat"], False),
    (["camoucat>=0.5.10,<0.6"], False),
    (["camoucore>=0.5.10"], False),
    (["camoucat>=0.5.10", "camoucore==0.8.1"], False),
    ([], False),
])
def test_an_old_names_wrapper_takes_any_later_release_of_the_new_name(requires, ok):
    assert any_later_release(requires, "camoucat") is ok
