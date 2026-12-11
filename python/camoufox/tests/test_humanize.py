"""Humanize launch configuration: myuri(), with the parts it is passed, or raw()
per channel, run by the driver. Nothing of it reaches the browser's config.
The setting itself is camoucore's (core/tests/test_humanize.py)."""


import pytest

from camoucore.camoufox import utils
from camoucore.camoufox.humanize import myuri, raw


def noop(*_args, **_kwargs):
    return None


@pytest.fixture
def captured_launch_config(monkeypatch):
    captured = {}

    monkeypatch.setattr(utils, "generate_fingerprint", lambda **_kwargs: object())
    monkeypatch.setattr(utils, "from_fpgen", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(utils, "get_screen_cons", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        utils, "_generate_random_font_subset", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(
        utils, "draw_voice_config", lambda *_args, **_kwargs: {"voices": []}
    )
    monkeypatch.setattr(utils, "validate_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(utils, "add_default_addons", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(utils, "fix_navigator_arch", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        utils, "follow_baseline_protection", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        utils, "clamp_window_dimensions", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(utils, "installed_verstr", lambda *_args, **_kwargs: "152.0")
    monkeypatch.setattr(utils, "launch_path", lambda *_args, **_kwargs: "/camoufox")
    monkeypatch.setattr(utils.LeakWarning, "warn", lambda *_args, **_kwargs: None)

    def capture_env(config, _target_os, **_kwargs):
        captured.clear()
        captured.update(config)
        return {}

    monkeypatch.setattr(utils, "get_env_vars", capture_env)

    def launch(humanize):
        utils.launch_options(
            humanize=humanize,
            block_webgl=True,
            i_know_what_im_doing=True,
        )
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
        {"mouse": myuri(move=noop), "keyboard": myuri(type=noop), "scroll": myuri(wheel=noop), "seed": 9,
         "settings": {"typing": {"wpm": 70}}},
        {"keyboard": raw(), "seed": 2**32 - 1},
    ],
)
def test_no_humanize_key_reaches_the_browser(captured_launch_config, humanize) -> None:
    config = captured_launch_config(humanize)
    assert not [key for key in config if key.startswith("humanize")]


def test_launch_options_refuses_in_browser_humanization(captured_launch_config) -> None:
    with pytest.raises(ValueError, match="the browser does not humanize input"):
        captured_launch_config(1.5)
