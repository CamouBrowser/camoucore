"""camera(page) on a real Camouwolf Pro build: ffmpeg's video in a page's getUserMedia, end to end.

Opt-in, as the other real-browser tests are:

    CAMOUWOLF_E2E=1 CAMOUWOLF_EXECUTABLE=/path/to/chrome pytest camouwolf/tests/test_page_camera_browser.py
"""

import functools
import glob
import http.server
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

from camoucore.camouwolf import Camouwolf, camera
from camoucore.camouwolf.page_camera import DEVICE

EXECUTABLE = os.environ.get('CAMOUWOLF_EXECUTABLE', '')
pytestmark = [
    pytest.mark.skipif(os.environ.get('CAMOUWOLF_E2E') != '1' or not EXECUTABLE, reason='needs CAMOUWOLF_E2E=1 and a browser'),
    pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg'),
]
CAM_JS = (Path(__file__).parents[2] / 'core' / 'tests' / 'data' / 'camera_page.js').read_text(encoding='utf-8')
RED, BLUE = (255, 0, 0), (0, 0, 255)


@pytest.fixture(scope='module')
def clips(tmp_path_factory):
    """One- and three-second clips, and the server that has them and the page."""
    directory = tmp_path_factory.mktemp('clips')
    for name, color, seconds in (('red.mp4', 'red', 3), ('blue.mp4', 'blue', 3), ('short.mp4', 'red', 1)):
        source = f'color={color}:s=1280x720:r=30:d={seconds}'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', source, '-pix_fmt', 'yuv420p',
                        '-movflags', 'faststart', str(directory / name)], check=True)
    (directory / 'index.html').write_text(
        '<!doctype html><title>camera</title><body><script>'
        'document.body.dataset.names = Object.getOwnPropertyNames(window).sort().join()</script>'
    )
    return directory


@pytest.fixture(scope='module')
def url(clips):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=str(clips)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}/'
    server.shutdown()


@pytest.fixture(scope='module', params=['linux', 'windows'])
def browser(request):
    with Camouwolf(executable_path=EXECUTABLE, os=request.param, headless=True) as running:
        yield running


@pytest.fixture()
def page(browser, url):
    page = browser.new_page()
    page.goto(url)
    page.evaluate(CAM_JS)
    yield page
    page.close()


def shows(page, color):
    """Read off the screen: an identity may not let a page read a canvas back."""
    png = page.screenshot(clip={'x': 100, 'y': 100, 'width': 8, 'height': 8})
    pixel = subprocess.run(['ffmpeg', '-v', 'error', '-i', '-', '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                           input=png, stdout=subprocess.PIPE, check=True).stdout[:3]
    return all(abs(a - b) <= 8 for a, b in zip(pixel, color))


@pytest.fixture()
def unset(page):
    """What a page that asks gets of this machine's own camera: a prompt, or an error if it has none."""
    return page.evaluate('cam.ask()')


def until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(0.05)


def test_a_video_plays_once_and_the_camera_is_off_again(page, clips, unset):
    camera(page).play(clips / 'red.mp4')
    assert page.evaluate('cam.open()')['state'] == 'live'
    page.wait_for_timeout(1500)
    got = page.evaluate('cam.sample()')
    assert got['size'] == [1280, 720] and got['state'] == 'live'
    assert 28 <= got['fps'] <= 32, got
    assert shows(page, RED)
    until(lambda: page.evaluate('cam.ended'))
    assert page.evaluate('cam.track.readyState') == 'ended'
    assert page.evaluate('cam.ask()') == unset


def test_a_looped_file_goes_on_without_a_pause_until_stop(page, clips, unset):
    camera(page).play(clips / 'short.mp4', loop=True)
    page.evaluate('cam.open()')
    page.wait_for_timeout(5000)
    got = page.evaluate('cam.sample()')
    assert got['state'] == 'live' and 28 <= got['fps'] <= 32 and got['pause'] < 0.5, got
    camera(page).stop()
    until(lambda: page.evaluate('cam.ended'))
    assert page.evaluate('cam.ask()') == unset


def test_another_video_replaces_the_one_on_screen(page, clips):
    camera(page).play(clips / 'red.mp4', loop=True)
    page.evaluate('cam.open()')
    until(lambda: shows(page, RED))
    camera(page).play(clips / 'blue.mp4', loop=True)
    until(lambda: shows(page, BLUE))
    assert page.evaluate('cam.track.readyState') == 'live' and not page.evaluate('cam.ended')


def test_the_camera_is_blocked_and_allowed_at_will(page, clips, unset):
    camera(page).play(clips / 'red.mp4', loop=True)
    page.evaluate('cam.open()')
    camera(page).block()
    until(lambda: page.evaluate('cam.ended'))
    assert page.evaluate('cam.ask()') == 'NotAllowedError'
    camera(page).play(clips / 'red.mp4', loop=True)
    assert page.evaluate('cam.ask()') == 'given'
    camera(page).stop()
    assert page.evaluate('cam.ask()') == unset


def test_a_video_from_a_url(page, url):
    camera(page).play(f'{url}red.mp4')
    page.evaluate('cam.open()')
    until(lambda: shows(page, RED))
    until(lambda: page.evaluate('cam.ended'))


def test_the_page_finds_nothing_added(page, clips):
    names = page.evaluate('document.body.dataset.names')
    assert 'navigator' in names
    camera(page).play(clips / 'red.mp4')
    page.reload()
    assert page.evaluate('document.body.dataset.names') == names


def test_the_page_reads_one_whole_webcam(page, clips):
    camera(page).play(clips / 'red.mp4', loop=True)
    label = page.evaluate('cam.open()')['label']
    assert label == DEVICE['label']
    got = page.evaluate("""async () => {
        const devices = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'videoinput');
        const [device] = devices;
        const {deviceId, groupId, width, height, frameRate} = cam.track.getSettings();
        const listed = device.getCapabilities(), track = cam.track.getCapabilities();
        return {count: devices.length, label: device.label, own: device instanceof InputDeviceInfo,
                same: device.deviceId === deviceId && device.groupId === groupId && deviceId.length === 64,
                mode: [width, height, Math.round(frameRate)],
                most: [track.width.max, track.height.max, track.frameRate.max],
                listed: [listed.width.max, listed.height.max, listed.frameRate.max]};
    }""")
    most = [DEVICE['width'], DEVICE['height'], DEVICE['frameRate']]
    assert got == {'count': 1, 'label': label, 'own': True, 'same': True, 'mode': [1280, 720, 30], 'most': most, 'listed': most}


def test_a_smaller_mode_and_the_same_device_after_a_reload(page, clips):
    camera(page).play(clips / 'red.mp4', loop=True)
    ids = []
    for _ in range(2):
        page.evaluate(CAM_JS)
        page.evaluate('cam.open({ width: 640, height: 480 })')
        until(lambda: page.evaluate('cam.times.length > 5'))
        assert page.evaluate('cam.sample()')['size'] == [640, 480]
        ids.append(page.evaluate('cam.track.getSettings().deviceId'))
        page.reload()
    assert ids[0] == ids[1]


def test_no_other_tab_has_the_camera(browser, page, clips, url, unset):
    camera(page).play(clips / 'red.mp4', loop=True)
    page.evaluate('cam.open()')
    other = browser.new_page()
    other.goto(url)
    other.evaluate(CAM_JS)
    assert other.evaluate('cam.ask()') == unset
    other.close()


def test_the_permission_follows(page, clips):
    page.evaluate("""async () => {
        const status = await navigator.permissions.query({name: 'camera'});
        window.states = [status.state];
        status.onchange = () => states.push(status.state);
    }""")
    before = page.evaluate('states[0]')
    camera(page).play(clips / 'short.mp4')
    until(lambda: page.evaluate('states.length') == 2)
    page.evaluate('cam.open()')
    until(lambda: page.evaluate('cam.ended'))
    until(lambda: page.evaluate('states.length') == 3)
    camera(page).block()
    until(lambda: page.evaluate('states.length') == 4)
    assert page.evaluate('states') == [before, 'granted', before, 'denied']


def test_a_frame_the_page_gives_no_camera_has_none(page, clips, url):
    other = url.replace('127.0.0.1', 'localhost')
    camera(page).play(clips / 'red.mp4', loop=True)
    for allow, want in (('', 'NotAllowedError'), ('camera', 'given')):
        page.evaluate("""([src, allow]) => new Promise((resolve) => {
            document.querySelector('iframe')?.remove();
            const frame = document.createElement('iframe');
            Object.assign(frame, {src, allow, onload: resolve});
            document.body.append(frame);
        })""", [other, allow])
        frame = next(f for f in page.frames if f.url == other)
        frame.evaluate(CAM_JS)
        assert frame.evaluate('cam.ask()') == want


def test_nothing_is_left_when_the_page_closes(page, clips):
    pattern = os.path.join(tempfile.gettempdir(), 'camouwolf-camera-*')
    before = set(glob.glob(pattern))
    camera(page).play(clips / 'red.mp4', loop=True)
    assert set(glob.glob(pattern)) - before
    page.evaluate('cam.open()')
    page.close()
    until(lambda: not set(glob.glob(pattern)) - before)
