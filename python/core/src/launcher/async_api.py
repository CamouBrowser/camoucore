"""The async API's context manager every launcher's (AsyncCamoucat(), ...) is,
and the lock that keeps two launches on one driver from interleaving their
CPU pinning."""

import asyncio
from typing import Any, Dict, Optional, Union

from playwright.async_api import Browser, BrowserContext, Playwright, PlaywrightContextManager


class AsyncBrowserManager(PlaywrightContextManager):
    """
    Wrapper around playwright.async_api.PlaywrightContextManager that automatically
    launches a browser and closes it when the context manager is exited. A
    launcher's subclass launches it with its AsyncNewBrowser.
    """

    def __init__(self, **launch_options: Any):
        super().__init__()
        self.launch_options: Dict[str, Any] = launch_options
        self.browser: Optional[Union[Browser, BrowserContext]] = None

    async def _new_browser(self, playwright: Playwright) -> Union[Browser, BrowserContext]:
        raise NotImplementedError

    async def __aenter__(self) -> Union[Browser, BrowserContext]:
        _playwright = await super().__aenter__()
        try:
            self.browser = await self._new_browser(_playwright)
        except BaseException as e:
            # Any launch failure (InvalidProxy, missing browser, bad options, ...)
            # must tear down the playwright session started above so the driver
            # process/connection is not leaked.
            await super().__aexit__(type(e), e, e.__traceback__)
            raise
        return self.browser

    async def __aexit__(self, *args: Any):
        # Run the base teardown even if browser.close() raises (e.g. the browser
        # process already crashed), so the playwright driver/connection is not leaked.
        try:
            if self.browser:
                await self.browser.close()
        finally:
            await super().__aexit__(*args)


_PIN_LOCKS: Dict[int, asyncio.Lock] = {}


def pin_lock(pid: int) -> asyncio.Lock:
    """The lock a launch holds while the driver `pid` is pinned: the browser
    inherits the driver's mask at spawn, so two concurrent launches on one
    driver must not interleave pin/restore."""
    # One lock per driver: a driver belongs to one event loop.
    lock = _PIN_LOCKS.get(pid)
    if lock is None:
        lock = _PIN_LOCKS[pid] = asyncio.Lock()
    return lock
