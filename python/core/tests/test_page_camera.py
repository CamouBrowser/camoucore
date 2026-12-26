"""A page's camera (page_camera.py): what a browser reading the video gets. How each launcher's
browser is told of it is in that launcher's tests."""

import os
import shutil
import socket
import subprocess
import time

import pytest

from camoucore import page_camera
from conftest import PRODUCT

needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='the browser stand-in connects to a Unix socket')


class Page:
    """A Playwright page, and what its camera told the browser."""

    def __init__(self):
        self.settings = settings = []

        class Camera(page_camera.PageCamera):
            def _send(self, access, video=''):
                settings.append({'access': access, 'video': video})

        Camera.PRODUCT = PRODUCT
        self.camera = Camera(self)

    def on(self, event, handler):
        assert event == 'close'
        self.close = handler


@pytest.fixture()
def page():
    made = Page()
    yield made
    made.close()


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


@needs_ffmpeg
def test_a_video_plays_once_and_says_so(page, clip):
    page.camera.play(clip)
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
    page.camera.allow()
    assert page.settings[-1]['video'] == ''
    page.camera.play(clip)
    assert page.settings[-1]['video'] not in ('', setting['video'])


@needs_ffmpeg
def test_another_video_replaces_a_playing_one_in_place(page, clip, tmp_path):
    page.camera.play(clip, loop=True)
    address = page.settings[-1]['video']
    reader = Reader(address)
    assert len(reader.frames(100)[1]) == 100, 'loop repeats a one-second file'
    blue = tmp_path / 'blue.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=64x36:r=10:d=1', str(blue)], check=True)
    page.camera.play(blue)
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
    page.camera.play(clip, loop=True)
    running.clear()  # the check that the file plays
    time.sleep(0.3)
    assert not running
    reader = Reader(page.settings[-1]['video'])
    reader.frames(3)
    reader.close()
    until(lambda: running and running[0].poll() is not None)
    directory = os.path.dirname(page.settings[-1]['video'])
    page.close()
    until(lambda: not os.path.exists(directory))


@needs_ffmpeg
def test_a_stream_that_fails_is_reported_once_and_does_not_end_the_video(page, caplog):
    page.camera.play('udp://nowhere.invalid:1')
    for _ in range(2):
        reader = Reader(page.settings[-1]['video'])
        assert reader.frames() == (b'', [], False)
        reader.close()
    assert len([r for r in caplog.records if 'will be started again' in r.message]) == 1


@needs_ffmpeg
def test_what_cannot_be_played_is_refused_before_the_browser_hears_of_it(page, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='is not a file'):
        page.camera.play(tmp_path / 'none.mp4')
    with pytest.raises(TypeError):
        page.camera.play(3)
    (tmp_path / 'text.mp4').write_text('no video')
    with pytest.raises(ValueError, match='cannot play'):
        page.camera.play(tmp_path / 'text.mp4')
    monkeypatch.setenv(PRODUCT.env_var('FFMPEG'), '/none/ffmpeg')
    with pytest.raises(ValueError, match=PRODUCT.env_var('FFMPEG')):
        page.camera.play('udp://127.0.0.1:1')
    assert page.settings == []
