"""A page's camera (page_camera.py): what it tells the browser. The video itself is
core/tests/test_page_camera.py, and test_page_camera_browser.py has the browser's side."""

import asyncio
import json
import re

import pytest

from camoucore.camoucat import camera, page_camera
from camoucore.camoucat.fingerprints import draw_media_devices

CONFIG = {'mediaDevices:enabled': True, 'mediaDevices:webcams': 1}


class Owner:
    """Stands for a Playwright object, and for its _impl_obj."""

    def __init__(self, parent=None):
        self._parent = parent


class Page(Owner):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = []
        self.handlers = {}

    def on(self, event, handler):
        self.handlers[event] = handler

    def add_init_script(self, *, script):
        self.settings.append(json.loads(re.fullmatch(r'camoucatCamera: \((.*)\);', script).group(1)))


@pytest.fixture()
def build(tmp_path):
    (tmp_path / 'launch.json').write_text('{"features": ["camera"], "rules": []}')
    return {'executable_path': str(tmp_path / 'camoucat-bin')}


@pytest.fixture()
def page(build):
    browser = Owner()
    page_camera.mark(browser, build, CONFIG)
    made = Page(Owner(browser))
    yield made
    made.handlers.get('close', lambda *_: None)()


def test_a_page_of_a_browser_without_a_camera_to_control_says_why(build, tmp_path):
    with pytest.raises(ValueError, match='not launched by Camoucat'):
        camera(Page(Owner()))
    for options, config, why in (
        ({'executable_path': str(tmp_path / 'no' / 'camoucat-bin')}, CONFIG, 'Camoucat Pro build'),
        ({}, CONFIG, 'Camoucat Pro build'),
        (build, {'mediaDevices:enabled': True, 'mediaDevices:webcams': 0}, 'camera=True'),
    ):
        browser = Owner()
        page_camera.mark(browser, options, config)
        with pytest.raises(ValueError, match=why):
            camera(Page(browser))


def test_a_page_has_one_camera_and_nothing_is_said_before_a_call(page):
    assert camera(page) is camera(page)
    assert page.settings == []


def test_allow_block_and_stop(page):
    camera(page).allow()
    camera(page).block()
    camera(page).stop()
    camera(page).stop()
    assert [(s['access'], s['video']) for s in page.settings] == [('allow', ''), ('block', ''), ('ask', ''), ('ask', '')]
    assert len({s['id'] for s in page.settings}) == 4, 'a repeated setting is a new one'


def test_the_async_api_awaits_the_setting(build):
    class AsyncPage(Page):
        async def add_init_script(self, *, script):
            super().add_init_script(script=script)

    browser = Owner()
    page_camera.mark(browser, build, CONFIG)
    page = AsyncPage(browser)
    asyncio.run(camera(page).block())
    assert page.settings[0]['access'] == 'block'


@pytest.mark.parametrize('os_key', ['win', 'mac', 'lin'])
def test_camera_draws_a_machine_that_has_one(os_key):
    drawn = [draw_media_devices(os_key, seed, True) for seed in range(200)]
    assert all(d['mediaDevices:webcams'] >= 1 for d in drawn)
    if os_key != 'mac':
        assert any(not draw_media_devices(os_key, seed)['mediaDevices:webcams'] for seed in range(200))
