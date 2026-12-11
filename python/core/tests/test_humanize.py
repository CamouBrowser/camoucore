"""The `humanize` setting (camoucore.launcher.humanize): myuri(), with the parts
it is passed, or raw() per channel, a seed and myuri's settings. What a launch
does with it is each launcher's test_humanize.py."""

import pytest

from camoucore.launcher.humanize import CHANNELS, Humanizer, cursory, myuri, raw
from conftest import PRODUCT

HUMANIZE = Humanizer(PRODUCT, {})
normalize = HUMANIZE.normalize


def noop(*_args, **_kwargs):
    return None


def test_no_humanize_is_raw_and_humanize_is_myuri() -> None:
    for off in (None, False):
        assert normalize(off) == ({channel: raw() for channel in CHANNELS}, None, {})
    assert normalize(True) == ({channel: myuri() for channel in CHANNELS}, None, {})
    engines, seed, settings = normalize({"scroll": myuri(into_view=noop), "keyboard": {"engine": "myuri", "options": {}},
                                         "seed": 5, "settings": {"typing": {"wpm": 70}}})
    assert engines["mouse"] == myuri() and engines["keyboard"] == myuri()
    assert engines["scroll"] == myuri(into_view=noop)
    assert seed == 5 and settings == {"typing": {"wpm": 70}}


def test_a_keyboard_wpm_becomes_the_typing_setting() -> None:
    """myuri(wpm=N) on the keyboard, the setting from before "settings", is
    settings typing.wpm beside the other settings; the engine keeps its parts."""
    engines, _, settings = normalize({"keyboard": myuri(type=noop, wpm=70), "settings": {"typing": {"mistake_multiplier": 0}}})
    assert engines["keyboard"] == myuri(type=noop)
    assert settings == {"typing": {"mistake_multiplier": 0, "wpm": 70}}
    assert normalize({"keyboard": {"engine": "myuri", "options": {"wpm": 70}}}).settings == {"typing": {"wpm": 70}}


def test_the_typing_speed_is_given_once() -> None:
    with pytest.raises(ValueError, match="typing speed is given twice"):
        normalize({"keyboard": myuri(wpm=70), "settings": {"typing": {"wpm": 90}}})


def test_cursory_is_myuri() -> None:
    assert cursory() == myuri() and cursory(move=noop) == myuri(move=noop)
    engines = normalize({"mouse": {"engine": "cursory", "options": {"move": noop}}, "scroll": cursory()}).engines
    assert engines == {"mouse": myuri(move=noop), "keyboard": myuri(), "scroll": myuri()}


def test_driven_channels_are_the_ones_not_raw() -> None:
    assert HUMANIZE.driven_channels(None) == ()
    assert HUMANIZE.driven_channels({"mouse": raw(), "scroll": raw()}) == ("keyboard",)


@pytest.mark.parametrize(
    "humanize",
    [1.5, 2, {"mouse": "cursory"}, {"mouse": {"engine": "auto", "options": {}}}],
)
def test_in_browser_humanization_is_refused_naming_the_launcher(humanize) -> None:
    with pytest.raises(ValueError, match=r"the browser does not humanize input.*\(camoutest\.humanize\)"):
        normalize(humanize)


@pytest.mark.parametrize(
    "humanize, message",
    [
        ({"touch": raw()}, "no channel"),
        ({"seed": -1}, "seed"),
        ({"seed": 2**32}, "seed"),
        ({"seed": True}, "seed"),
        ({"seed": "1"}, "seed"),
        ({"mouse": 3}, "is not an engine"),
        ({"mouse": {"engine": "myuri", "options": {"speed": 1}}}, r"myuri\(\) has no part 'speed'"),
        ({"mouse": {"engine": "cursory", "options": {"maxTime": 1}}}, r"myuri\(\) has no part 'maxTime'"),
        ({"mouse": myuri(type=noop)}, r'humanize\["mouse"\]: myuri\(type=...\) is not a mouse part'),
        ({"mouse": {"engine": "myuri", "options": {"wpm": 70}}}, r"myuri\(wpm=...\) is not a mouse part"),
        ({"settings": 70}, r'humanize\["settings"\] must be a dict'),
        ({"settings": {"typing": {"speed": 70}}}, r"humanize\[\"settings\"\]: myuri: unknown settings key 'speed'"),
        ({"keyboard": {"engine": "myuri", "options": {"type": "fast"}}}, "takes the function that replaces the part"),
        ({"mouse": {"engine": "custom", "fn": noop}}, "is not an engine"),
        ({"mouse": {"engine": "raw", "options": {"speed": 1}}}, "takes no options"),
    ],
)
def test_malformed_settings_are_refused(humanize, message) -> None:
    with pytest.raises(ValueError, match=message):
        normalize(humanize)


def test_the_sync_api_names_the_launchers_async_class() -> None:
    async def mover(page, x, y, **_):
        pass

    with pytest.raises(ValueError, match=r"or use AsyncCamoutest\.$"):
        HUMANIZE.check({"mouse": myuri(move=mover)}, is_async=False)
