"""A page's camera (page_camera.py): what it tells the browser, and what a browser reading the
video gets. test_page_camera_browser.py has the browser's side."""

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import time

import pytest

from camoucore.camoucat import camera, page_camera
from camoucore.camoucat.fingerprints import draw_media_devices

needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='the browser stand-in connects to a Unix socket')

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


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp('clip') / 'a:clip.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=320x240:r=10:d=1', f'file:{path}'], check=True)
    return path


class Reader:
    """The browser with the camera on."""

    def __init__(self, address, request=b'64x36@30\n'):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(10)
        self.socket.connect(address)
        self.socket.sendall(request)
        self.file = self.socket.makefile('rb')

    def frames(self, limit=10_000):
        """(header, frames, whether END followed)"""
        header = self.file.readline()
        size = 64 * 36 * 3 // 2
        frames = []
        while len(frames) < limit:
            line = self.file.readline()
            if line != b'FRAME\n':
                return header, frames, line == b'END\n'
            frames.append(self.file.read(size))
        return header, frames, False

    def close(self):
        self.file.close()
        self.socket.close()


def until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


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


@needs_ffmpeg
def test_a_video_plays_once_and_says_so(page, clip):
    camera(page).play(clip)
    (setting,) = page.settings
    assert setting['access'] == 'allow'
    reader = Reader(setting['video'])
    header, frames, ended = reader.frames()
    assert header.startswith(b'YUV4MPEG2 W64 H36 F30:1') and ended
    # One second of 10 fps, at the 30 the camera asked for.
    assert 28 <= len(frames) <= 32
    luma, cb, cr = frames[5][0], frames[5][64 * 36], frames[5][64 * 36 * 5 // 4]
    assert abs(luma - 81) <= 3 and abs(cb - 90) <= 3 and abs(cr - 240) <= 3, 'BT.601 red'
    reader.close()

    # What it was given is over: allow() does not bring it back, play() does.
    camera(page).allow()
    assert page.settings[-1]['video'] == ''
    camera(page).play(clip)
    assert page.settings[-1]['video'] not in ('', setting['video'])


@needs_ffmpeg
def test_another_video_replaces_a_playing_one_in_place(page, clip, tmp_path):
    camera(page).play(clip, loop=True)
    address = page.settings[-1]['video']
    reader = Reader(address)
    assert len(reader.frames(100)[1]) == 100, 'loop repeats a one-second file'
    blue = tmp_path / 'blue.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=64x36:r=10:d=1', str(blue)], check=True)
    camera(page).play(blue)
    assert page.settings[-1]['video'] == address
    assert not reader.frames()[2], 'the connection closes with no END: the browser makes another'
    reader.close()
    reader = Reader(address)
    _, frames, ended = reader.frames()
    assert ended and abs(frames[0][64 * 36] - 240) <= 3
    reader.close()


@needs_ffmpeg
def test_ffmpeg_runs_only_while_the_camera_is_on(page, clip, monkeypatch):
    running = []
    popen = subprocess.Popen
    monkeypatch.setattr(page_camera.subprocess, 'Popen', lambda *a, **k: running.append(popen(*a, **k)) or running[-1])
    camera(page).play(clip, loop=True)
    running.clear()  # the check that the file plays
    time.sleep(0.3)
    assert not running
    reader = Reader(page.settings[-1]['video'])
    reader.frames(3)
    reader.close()
    until(lambda: running and running[0].poll() is not None)
    directory = os.path.dirname(page.settings[-1]['video'])
    page.handlers['close']()
    until(lambda: not os.path.exists(directory))


@needs_ffmpeg
def test_a_stream_that_fails_is_reported_once_and_does_not_end_the_video(page, caplog):
    camera(page).play('udp://nowhere.invalid:1')
    for _ in range(2):
        reader = Reader(page.settings[-1]['video'])
        assert reader.frames() == (b'', [], False)
        reader.close()
    assert len([r for r in caplog.records if 'will be started again' in r.message]) == 1


@needs_ffmpeg
def test_what_cannot_be_played_is_refused_before_the_browser_hears_of_it(page, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='is not a file'):
        camera(page).play(tmp_path / 'none.mp4')
    with pytest.raises(TypeError):
        camera(page).play(3)
    (tmp_path / 'text.mp4').write_text('no video')
    with pytest.raises(ValueError, match='cannot play'):
        camera(page).play(tmp_path / 'text.mp4')
    monkeypatch.setenv('CAMOUCAT_FFMPEG', '/none/ffmpeg')
    with pytest.raises(ValueError, match='CAMOUCAT_FFMPEG'):
        camera(page).play('udp://127.0.0.1:1')
    assert page.settings == []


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
