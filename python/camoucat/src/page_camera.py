"""
The camera of a page (camoucore.page_camera) in a Camoucat Pro browser, which
(TargetRegistry.js) takes the setting out of the page's init scripts before any of
them reach the page.
"""

import itertools
import json
from typing import Any, Dict, List

from camoucore.page_camera import PageCamera

from .pkgman import build_file
from .product import PRODUCT

# Set on what a launcher launched (mark).
_LAUNCH = '_camoucat_camera_launch'
_CAMERA = '_camoucat_camera'
# What the build's launch.json names under "features".
_FEATURE = 'camera'
_IDS = itertools.count(1)


def mark(target: Any, from_options: Dict[str, Any], config: Dict[str, Any]) -> None:
    """Note on a launched browser or persistent context whether its pages have a
    camera to control, and if not, why."""
    executable = from_options.get('executable_path')
    if not executable or _FEATURE not in _features(str(executable)):
        reason = 'it needs a Camoucat Pro build whose cameras can play a video, and this browser has none.'
    elif not config.get('mediaDevices:enabled') or not config.get('mediaDevices:webcams'):
        reason = 'this identity has no camera. Launch with camera=True to draw one that has.'
    else:
        reason = ''
    setattr(getattr(target, '_impl_obj', target), _LAUNCH, reason)


def _features(executable: str) -> List[str]:
    try:
        return list(json.loads(build_file(executable, 'launch.json').read_text(encoding='utf-8')).get('features', []))
    except FileNotFoundError:
        return []


def camera(page: Any) -> 'Camera':
    """The camera of `page`, a Playwright page of a browser Camoucat Pro launched.

        camera(page).play('clip.mp4')

    On a page of the async API every method is awaited: `await camera(page).play(...)`.
    """
    impl = getattr(page, '_impl_obj', page)
    found = getattr(impl, _CAMERA, None)
    if found is None:
        owner = impl
        while owner is not None and not hasattr(owner, _LAUNCH):
            owner = getattr(owner, '_parent', None)
        reason = getattr(owner, _LAUNCH, 'its browser was not launched by Camoucat.')
        if reason:
            raise ValueError(f'camera(page): {reason}')
        found = Camera(page)
        setattr(impl, _CAMERA, found)
    return found


class Camera(PageCamera):
    __doc__ = PageCamera.__doc__

    PRODUCT = PRODUCT

    def _send(self, access: str, video: str = '') -> Any:
        # The id makes a repeated setting a new one: the browser may have ended the last.
        setting = json.dumps({'access': access, 'video': video, 'id': next(_IDS)}, separators=(',', ':'))
        return self._page.add_init_script(script=f'camoucatCamera: ({setting});')
