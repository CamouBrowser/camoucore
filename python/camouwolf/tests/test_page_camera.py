"""A page's camera (page_camera.py): the command the browser is given. The video itself is
core/tests/test_page_camera.py, and test_page_camera_browser.py has the browser's side."""

import asyncio
import os
import shutil
import subprocess

import pytest
from playwright._impl._errors import Error

from camoucore.camouwolf import camera, page_camera


class Page:
    """A Playwright page, its context and its CDP session."""

    def __init__(self, error=None):
        self.context = self
        self.sent = []
        self.sessions = 0
        self.error = error
        self.close = lambda: None

    def on(self, event, handler):
        self.close = handler

    def new_cdp_session(self, page):
        self.sessions += 1
        return self

    def send(self, method, params):
        if self.error:
            raise Error(self.error)
        self.sent.append((method, params))


class AsyncPage(Page):
    async def new_cdp_session(self, page):
        return super().new_cdp_session(page)

    async def send(self, method, params):
        super().send(method, params)


@pytest.fixture()
def clip(tmp_path):
    if not shutil.which('ffmpeg'):
        pytest.skip('needs ffmpeg')
    path = tmp_path / 'clip.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=64x36:r=10:d=1', str(path)], check=True)
    return path


def test_the_browser_is_told_once_per_call_on_one_session(clip):
    page = Page()
    assert camera(page) is camera(page)
    assert not page.sent and not page.sessions
    camera(page).play(clip)
    camera(page).allow()
    camera(page).block()
    camera(page).stop()
    assert page.sessions == 1 and {method for method, _ in page.sent} == {'Emulation.setCamera'}
    video = page.sent[0][1]['video']
    assert video == {'address': video['address'], **page_camera.DEVICE}
    assert [params for _, params in page.sent] == [
        {'access': 'allow', 'video': video}, {'access': 'allow', 'video': video}, {'access': 'block', 'video': {**video, 'address': ''}},
        {'access': 'ask'},
    ]


def test_the_async_api_awaits_the_command():
    page = AsyncPage()
    asyncio.run(camera(page).block())
    assert page.sent == [('Emulation.setCamera', {'access': 'block', 'video': {'address': '', **page_camera.DEVICE}})]


@pytest.mark.parametrize('kind', [Page, AsyncPage])
def test_a_browser_without_the_command_says_so_and_no_video_is_left(kind, clip, monkeypatch):
    feeds = []
    feed = page_camera.PageCamera.play.__globals__['CameraFeed']
    monkeypatch.setitem(page_camera.PageCamera.play.__globals__, 'CameraFeed', lambda *a: feeds.append(feed(*a)) or feeds[-1])
    page = kind("Protocol error (Emulation.setCamera): 'Emulation.setCamera' wasn't found")
    with pytest.raises(ValueError, match='Camouwolf Pro build'):
        result = camera(page).play(clip)
        if kind is AsyncPage:
            asyncio.run(result)
    assert os.name == 'nt' or not os.path.exists(feeds[0].address)
    with pytest.raises(Error, match='closed'):
        camera(Page('Target closed')).stop()
