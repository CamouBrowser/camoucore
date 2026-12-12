"""A launch whose CPU pin cannot be applied says so (daijro/camoufox#1085).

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
