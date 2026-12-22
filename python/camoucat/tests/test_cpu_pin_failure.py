"""A launch whose CPU pin cannot be applied says so (daijro/camoucat#1085).

The identity already reports the pinned core count, so a launch that went on
unpinned without a word left a page measuring the host's cores instead.
"""

import asyncio

import pytest

from camoucore._warnings import LeakWarning
from camoucore.camoucat import async_api, sync_api, utils


class Boom(Exception):
    pass


def _raise(*args, **kwargs):
    raise Boom()


class Playwright:
    """A driver whose process cannot be read: it has no connection."""

    class Firefox:
        launch = staticmethod(_raise)

    firefox = Firefox()


@pytest.fixture(autouse=True)
def pinned_launch(monkeypatch):
    for api in (sync_api, async_api):
        monkeypatch.setattr(api, "launch_options", lambda **kw: {})
        monkeypatch.setattr(api, "host_identity", lambda *a: None)
    monkeypatch.setattr(utils, "pinned_core_count", lambda from_options: 4)


def test_sync_warns_when_the_driver_cannot_be_pinned():
    with pytest.warns(LeakWarning, match="pinned to the 4 CPU cores"), pytest.raises(Boom):
        sync_api.NewBrowser(Playwright())


def test_async_warns_when_the_driver_cannot_be_pinned():
    with pytest.warns(LeakWarning, match="pinned to the 4 CPU cores"), pytest.raises(Boom):
        asyncio.run(async_api.AsyncNewBrowser(Playwright()))


@pytest.mark.parametrize("option, pinned", [({}, [4]), ({"pin_cpu_cores": None}, [4]), ({"pin_cpu_cores": False}, [])])
def test_a_launch_pins_unless_the_caller_turns_it_off(monkeypatch, option, pinned):
    # The identity reports its drawn core count, so the browser is pinned to it
    # by default; pin_cpu_cores=False is the opt-out.
    from camoucore import cpu_affinity

    seen = []
    monkeypatch.setattr(utils, "driver_pid", lambda playwright: 1)
    monkeypatch.setattr(cpu_affinity, "pin_driver", lambda pid, count: seen.append(count))
    with pytest.raises(Boom):
        sync_api.NewBrowser(Playwright(), **option)
    assert seen == pinned
    seen.clear()
    with pytest.raises(Boom):
        asyncio.run(async_api.AsyncNewBrowser(Playwright(), **option))
    assert seen == pinned
