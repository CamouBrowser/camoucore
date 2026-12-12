"""The wrapper check's pin rule follows camoucore's browser_pin.pin_file."""

import json

import pytest

from camou_browser_ci.check_wrapper import expected_pin_file, pin_names_build

STAMPED = {"tag": "v159.0-beta.44", "repo": "daijro/camoufox", "repo_name": "official",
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
    # (camoufox#1186 failed its wrapper check after camoucore#35).
    ({}, STAMPED, "driver"),
])
def test_the_launcher_reads_the_wrappers_pin_when_it_names_a_build(tmp_path, wrapper, driver, reads):
    paths = {"wrapper": write(tmp_path / "wrapper.json", wrapper), "driver": write(tmp_path / "driver.json", driver)}
    assert expected_pin_file(paths["wrapper"], paths["driver"]) == paths[reads]
