"""Humanize launch configuration: myuri(), with the parts it is passed, or raw()
per channel, run by the driver. Nothing of it reaches the browser's config.
The setting itself is camoucore's (core/tests/test_humanize.py)."""


import pytest

from camoucore.camouwolf import utils
from camoucore.camouwolf.humanize import myuri, raw


def noop(*_args, **_kwargs):
    return None


@pytest.fixture
def captured_launch_config(options, monkeypatch):
    captured = {}
    real = utils.get_env_vars

    def capture_env(config, *args, **kwargs):
        captured.clear()
        captured.update(config)
        return real(config, *args, **kwargs)

    monkeypatch.setattr(utils, "get_env_vars", capture_env)

    def launch(humanize):
        options(humanize=humanize, os="linux", i_know_what_im_doing=True)
        return captured.copy()

    return launch


@pytest.mark.parametrize(
    "humanize",
    [
        None,
        False,
        True,
        {},
        {"mouse": raw()},
        {"mouse": myuri(move=noop), "keyboard": myuri(type=noop, wpm=70), "scroll": myuri(wheel=noop), "seed": 9},
        {"keyboard": raw(), "seed": 2**32 - 1},
    ],
)
def test_no_humanize_key_reaches_the_browser(captured_launch_config, humanize) -> None:
    config = captured_launch_config(humanize)
    assert not [key for key in config if key.startswith("humanize")]


def test_launch_options_refuses_in_browser_humanization(captured_launch_config) -> None:
    with pytest.raises(ValueError, match="the browser does not humanize input"):
        captured_launch_config(1.5)
