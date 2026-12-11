"""The sync API's context manager every launcher's (Camoufox(), ...) is."""

from typing import Any, Dict, Optional, Union

from playwright.sync_api import Browser, BrowserContext, Playwright, PlaywrightContextManager


class BrowserManager(PlaywrightContextManager):
    """
    Wrapper around playwright.sync_api.PlaywrightContextManager that automatically
    launches a browser and closes it when the context manager is exited. A
    launcher's subclass launches it with its NewBrowser.
    """

    def __init__(self, **launch_options: Any):
        super().__init__()
        self.launch_options: Dict[str, Any] = launch_options
        self.browser: Optional[Union[Browser, BrowserContext]] = None

    def _new_browser(self, playwright: Playwright) -> Union[Browser, BrowserContext]:
        raise NotImplementedError

    def __enter__(self) -> Union[Browser, BrowserContext]:
        super().__enter__()
        try:
            self.browser = self._new_browser(self._playwright)
        except BaseException as e:
            # Any launch failure (InvalidProxy, missing browser, bad options, ...)
            # must tear down the playwright session started above. Leaking it leaves
            # the sync API's event loop in a "running" state, so every later sync
            # launcher/Playwright start in this thread fails with "Sync API inside
            # the asyncio loop" until the process restarts (#82).
            super().__exit__(type(e), e, e.__traceback__)
            raise
        return self.browser

    def __exit__(self, *args: Any):
        # Run the base teardown even if browser.close() raises (e.g. the browser
        # process already crashed). Skipping it leaks the sync API's event loop in a
        # "running" state, so every later sync launcher/Playwright start in the same
        # thread fails with "Sync API inside the asyncio loop" until process restart.
        try:
            if self.browser:
                self.browser.close()
        finally:
            super().__exit__(*args)
