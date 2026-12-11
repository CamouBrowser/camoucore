"""Driver calls that reach the page as a person's actions would
(camoucore.launcher.driver_defaults)."""


class TestScreenshotCaret:
    """A screenshot of a page a launcher launched defaults to caret="initial":
    Playwright's caret hiding writes the page's style attributes."""

    class Owner:
        def __init__(self, parent=None):
            self._parent = parent

    @staticmethod
    def shot(owner, **kwargs):
        import asyncio

        from camoucore.launcher import driver_defaults

        async def original(self, **kw):
            return kw

        return asyncio.run(driver_defaults._with_caret_default(original)(owner, **kwargs))

    def test_pages_under_a_launch_keep_the_caret(self):
        from camoucore.launcher import driver_defaults

        browser = driver_defaults.mark(self.Owner())
        handle = self.Owner(self.Owner(self.Owner(self.Owner(browser))))  # handle, frame, page, context
        assert self.shot(handle, caret=None)["caret"] == "initial"
        assert self.shot(handle)["caret"] == "initial"

    def test_the_callers_caret_wins(self):
        from camoucore.launcher import driver_defaults

        page = self.Owner(driver_defaults.mark(self.Owner()))
        assert self.shot(page, caret="hide")["caret"] == "hide"

    def test_other_browsers_are_left_alone(self):
        assert self.shot(self.Owner(self.Owner()), caret=None)["caret"] is None

    def test_fill_clicks_a_text_field_without_focus_first(self):
        import asyncio

        from camoucore.launcher import driver_defaults

        clicks = []
        evaluates = []

        class Field:
            def __init__(self, needs_click, lands):
                self.needs_click = needs_click
                self.lands = lands
                self.first = self

            async def evaluate(self, expression, timeout=None):
                evaluates.append(timeout)
                if expression == driver_defaults.FILL_NEEDS_CLICK:
                    return self.needs_click
                return None if self.lands else '<div> intercepts pointer events'

            async def scroll_into_view_if_needed(self, timeout=None):
                pass

            async def click(self, **kwargs):
                clicks.append(kwargs)

        async def original(self, selector, **kwargs):
            return selector

        browser = driver_defaults.mark(self.Owner())
        for needs_click, lands in ((True, True), (False, True), (True, False)):
            frame = self.Owner(browser)
            frame.locator = lambda selector, field=Field(needs_click, lands): field
            assert asyncio.run(driver_defaults._frame_fill_clicks_first(original)(frame, "#f", timeout=5)) == "#f"
        assert clicks == [{"timeout": 5, "force": None}]  # a covered field fills as it would have
        assert set(evaluates) == {5}  # a missing field fails within the caller's timeout

    def test_installs_once_on_page_and_element_handle(self):
        from playwright._impl._element_handle import ElementHandle
        from playwright._impl._page import Page

        from camoucore.launcher import driver_defaults

        driver_defaults.mark(self.Owner())
        driver_defaults.mark(self.Owner())
        for cls in (Page, ElementHandle):
            assert getattr(cls.screenshot, driver_defaults._MARK, False)
            assert not getattr(cls.screenshot.__wrapped__, driver_defaults._MARK, False)

    def test_fill_wraps_frame_fill_on_playwright_without_frame__fill(self, monkeypatch):
        # Playwright before 1.54 has no Frame._fill; launching must not fail there.
        from playwright._impl import _frame

        from camoucore.launcher import driver_defaults

        class OldFrame:
            async def fill(self, selector, value, **kwargs):
                return value

        monkeypatch.setattr(_frame, "Frame", OldFrame)
        driver_defaults.mark(self.Owner())
        assert getattr(OldFrame.fill, driver_defaults._MARK, False)
        assert not hasattr(OldFrame, "_fill")
