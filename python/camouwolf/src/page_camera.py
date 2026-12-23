"""
The camera of a page (camoucore.page_camera) in a Camouwolf Pro browser, which takes
the setting as a DevTools command (Emulation.setCamera) and keeps it for the tab.
"""

import inspect
from typing import Any

from playwright._impl._errors import Error

from camoucore.page_camera import PageCamera

from .product import PRODUCT

_CAMERA = '_camouwolf_camera'
# What a page reads of a camera that plays a video: a common webcam, named as
# Chrome names a USB one on every OS.
DEVICE = {'label': 'HD Pro Webcam C920 (046d:082d)', 'width': 1920, 'height': 1080, 'frameRate': 30}


def camera(page: Any) -> 'Camera':
    """The camera of `page`, a Playwright page of a Camouwolf Pro browser.

        camera(page).play('clip.mp4')

    On a page of the async API every method is awaited: `await camera(page).play(...)`.
    """
    impl = getattr(page, '_impl_obj', page)
    found = getattr(impl, _CAMERA, None)
    if found is None:
        found = Camera(page)
        setattr(impl, _CAMERA, found)
    return found


class Camera(PageCamera):
    __doc__ = PageCamera.__doc__

    PRODUCT = PRODUCT
    _session: Any = None

    def _send(self, access: str, video: str = '') -> Any:
        # A blocked page has the webcam too: it is refused one, not told there is none.
        setting = {'access': access, **({'video': {'address': video, **DEVICE}} if video or access == 'block' else {})}
        context = self._page.context
        if inspect.iscoroutinefunction(context.new_cdp_session):
            return self._send_async(context, setting)
        try:
            self._session = self._session or context.new_cdp_session(self._page)
            self._session.send('Emulation.setCamera', setting)
        except Error as error:
            raise self._refused(error) from error

    async def _send_async(self, context: Any, setting: Any) -> None:
        try:
            self._session = self._session or await context.new_cdp_session(self._page)
            await self._session.send('Emulation.setCamera', setting)
        except Error as error:
            raise self._refused(error) from error

    def _refused(self, error: Error) -> Exception:
        self._drop()
        if "wasn't found" in error.message:
            return ValueError(
                'camera(page): it needs a Camouwolf Pro build whose cameras can play a video, and this browser has none.'
            )
        return error
