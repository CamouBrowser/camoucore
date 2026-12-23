"""
A page's camera, controlled while the browser runs: a video for it to play, and
whether the page may use it.

Camoucat Pro only. The browser (TargetRegistry.js) takes the setting out of the page's init
scripts before any of them reach the page. It connects to the page's CameraFeed
only while the page has the camera on, says what size it wants, and reads a
YUV4MPEG2 stream, then the line "END" when the video is over. ffmpeg decodes, so
nothing is decoded for a camera nobody opened.
"""

import atexit
import itertools
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .pkgman import build_file
from .product import PRODUCT

log = logging.getLogger(__name__)

Video = Union[str, 'os.PathLike[str]']

# Set on what a launcher launched (mark).
_LAUNCH = '_camoucat_camera_launch'
_CAMERA = '_camoucat_camera'
# What the build's launch.json names under "features".
_FEATURE = 'camera'
_POLL_S = 0.1
_PROBE_TIMEOUT_S = 30
_CHUNK = 1 << 20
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


class Camera:
    """
    One page's camera. Until a method is called it is as the browser has it:
    the page's request raises Firefox's permission prompt.
    """

    def __init__(self, page: Any) -> None:
        self._page = page
        self._feed: Optional['CameraFeed'] = None
        page.on('close', lambda *_: self._drop())

    def play(self, video: Video, *, loop: bool = False) -> Any:
        """
        Allow the camera and have it play `video`: a file, or the URL of a
        stream ffmpeg reads. It starts when the page turns the camera on, from the
        beginning each time. When it is over the page's track ends and the camera
        is off again, back to the prompt. `loop` repeats a file until stop().
        While the page is watching one video, another one replaces it in place.
        """
        source = _source(video, loop)
        ffmpeg = _ffmpeg()
        _probe(ffmpeg, video)
        if self._feed is None or not self._feed.change(source):
            self._drop()
            self._feed = CameraFeed(ffmpeg, source)
        return self._send('allow', self._feed.address)

    def stop(self) -> Any:
        """Take the video away: the page's track ends, and the camera is back to the prompt."""
        self._drop()
        return self._send('ask')

    def allow(self) -> Any:
        """Let the page use the camera without a prompt. A video being played goes on."""
        return self._send('allow', self._feed.address if self._feed is not None and not self._feed.over else '')

    def block(self) -> Any:
        """Refuse the page the camera, and stop it if it is on."""
        self._drop()
        return self._send('block')

    def _drop(self) -> None:
        if self._feed is not None:
            self._feed.close()
        self._feed = None

    def _send(self, access: str, video: str = '') -> Any:
        # The id makes a repeated setting a new one: the browser may have ended the last.
        setting = json.dumps({'access': access, 'video': video, 'id': next(_IDS)}, separators=(',', ':'))
        return self._page.add_init_script(script=f'camoucatCamera: ({setting});')


def _ffmpeg() -> str:
    named = PRODUCT.getenv('FFMPEG')
    found = shutil.which(named or 'ffmpeg')
    if found is None:
        raise ValueError(
            f'A camera video needs ffmpeg, and {named or "ffmpeg"} was not found: '
            f'install it, or name it in {PRODUCT.env_var("FFMPEG")}.'
        )
    return found


def _is_url(video: Video) -> bool:
    return isinstance(video, str) and '://' in video


def _source(video: Video, loop: bool = False) -> List[str]:
    """ffmpeg's input arguments."""
    if not isinstance(video, (str, os.PathLike)) or not str(video):
        raise TypeError(f'A camera video is a path or a URL, not {video!r}')
    if _is_url(video):
        return ['-i', str(video)]
    path = Path(video).expanduser().absolute()
    if not path.is_file():
        raise ValueError(f'Camera video: {path} is not a file')
    # "file:", so that a colon in the name is not read as a protocol.
    return [*(['-stream_loop', '-1'] if loop else []), '-i', f'file:{path}']


def _probe(ffmpeg: str, video: Video) -> None:
    """Raise unless ffmpeg decodes a frame of the file. A stream is not opened before a
    page asks for it: its source may take one reader, or not be up yet."""
    if _is_url(video):
        return
    result = subprocess.run(
        [ffmpeg, '-nostdin', '-v', 'error', '-xerror', *_source(video), '-map', '0:v:0', '-frames:v', '1',
         '-f', 'null', '-'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=_PROBE_TIMEOUT_S,
    )
    if result.returncode:
        raise ValueError(f'Camera video: ffmpeg cannot play {video}: {result.stderr.decode(errors="replace").strip()}')


def command(ffmpeg: str, source: List[str], request: str) -> List[str]:
    """ffmpeg's arguments for a camera that asked for `request`, "<width>x<height>@<fps>"."""
    width, height, rate = (int(n) for n in re.fullmatch(r'(\d+)x(\d+)@(\d+)', request).groups())  # type: ignore[union-attr]
    # The picture fills the frame, cropped where its shape differs, in the
    # colours a camera's I420 has: BT.601, limited range.
    filters = (
        f'fps={rate},scale={width}:{height}:force_original_aspect_ratio=increase'
        f':out_color_matrix=bt601:out_range=tv,crop={width}:{height},setsar=1,format=yuv420p'
    )
    return [ffmpeg, '-nostdin', '-v', 'error', *source, '-map', '0:v:0', '-vf', filters, '-f', 'yuv4mpegpipe', '-']


class CameraFeed:
    """Listens for the browser, and answers each connection with the video."""

    def __init__(self, ffmpeg: str, source: List[str]) -> None:
        self._ffmpeg = ffmpeg
        self._source = source
        self._version = 0
        self._lock = threading.Lock()
        self._closed = threading.Event()
        # The video was played to its end: the browser has turned the camera off.
        self.over = False
        self._reported: Optional[str] = None
        self._listener = _PipeListener() if os.name == 'nt' else _SocketListener()
        self.address = self._listener.address
        threading.Thread(target=self._accept, name='camoucat-camera', daemon=True).start()
        atexit.register(self.close)

    def change(self, source: List[str]) -> bool:
        """Play another video from now on. False when the last one is over."""
        with self._lock:
            if not self.over:
                self._source = source
                self._version += 1
            return not self.over

    def close(self) -> None:
        self._closed.set()
        self._listener.close()
        atexit.unregister(self.close)

    def _accept(self) -> None:
        while not self._closed.is_set():
            connection = self._listener.accept()
            if connection is not None:
                threading.Thread(target=self._serve, args=(connection,), name='camoucat-camera', daemon=True).start()

    def _serve(self, connection: Any) -> None:
        with self._lock:
            version, source = self._version, self._source
        try:
            request = connection.read_line()
            if not request:
                return
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(
                    command(self._ffmpeg, source, request),
                    stdin=subprocess.DEVNULL, stdout=connection.ffmpeg_stdout, stderr=errors,
                )
                try:
                    while connection.pump(process):
                        if self._closed.is_set() or version != self._version:
                            return
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    if process.stdout:
                        process.stdout.close()
                if process.returncode == 0:
                    with self._lock:
                        if version != self._version:
                            return
                        self.over = True
                    connection.send(b'END\n')
                    # What a Windows pipe still holds is lost when this end closes first.
                    while connection.is_open() and not self._closed.wait(_POLL_S):
                        pass
                    return
                errors.seek(0)
                # Without the addresses ffmpeg names its contexts by, which differ on every run.
                said = re.sub(r' @ 0x[0-9a-f]+', '', errors.read().decode(errors='replace')).strip()
            if connection.is_open() and said != self._reported:
                self._reported = said
                log.warning('Camera video: ffmpeg stopped, and will be started again: %s', said)
                self._closed.wait(_POLL_S)
        except OSError:
            pass  # The page turned the camera off.
        finally:
            connection.close()


class _SocketListener:
    def __init__(self) -> None:
        import socket

        # The directory is this user's only.
        self._directory = tempfile.mkdtemp(prefix=f'{PRODUCT.name}-camera-')
        self.address = os.path.join(self._directory, 's')
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.bind(self.address)
        self._socket.listen()
        self._socket.settimeout(_POLL_S)

    def accept(self) -> Optional['_SocketConnection']:
        try:
            return _SocketConnection(self._socket.accept()[0])
        except OSError:  # a timeout too
            return None

    def close(self) -> None:
        self._socket.close()
        shutil.rmtree(self._directory, ignore_errors=True)


class _SocketConnection:
    def __init__(self, connection: Any) -> None:
        self._socket = connection
        self._socket.setblocking(True)
        # ffmpeg writes to the browser itself.
        self.ffmpeg_stdout = connection

    def read_line(self) -> str:
        self._socket.settimeout(5)
        line = self._socket.makefile('rb', buffering=0).readline(64).decode('ascii', 'replace').strip()
        self._socket.settimeout(None)
        return line

    def is_open(self) -> bool:
        import socket

        try:
            return self._socket.recv(1, socket.MSG_DONTWAIT) != b''
        except BlockingIOError:
            return True
        except OSError:
            return False

    def pump(self, process: Any) -> bool:
        """Whether ffmpeg is still to be waited for. A stream that sends nothing never
        writes, so never learns that the browser left."""
        try:
            process.wait(_POLL_S)
            return False
        except subprocess.TimeoutExpired:
            if self.is_open():
                return True
            raise BrokenPipeError from None

    def send(self, data: bytes) -> None:
        self._socket.sendall(data)

    def close(self) -> None:
        self._socket.close()


class _PipeListener:
    """Windows: a named pipe, one instance per connection."""

    def __init__(self) -> None:
        self.address = rf'\\.\pipe\{PRODUCT.name}-camera-{secrets.token_hex(16)}'
        self._closed = False
        self._next = self._create(first=True)

    def _create(self, first: bool = False) -> int:
        import _winapi

        return _winapi.CreateNamedPipe(
            self.address,
            _winapi.PIPE_ACCESS_DUPLEX | (_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0),
            0x8,  # bytes, blocking, PIPE_REJECT_REMOTE_CLIENTS
            _winapi.PIPE_UNLIMITED_INSTANCES, _CHUNK, _CHUNK, 0, _winapi.NULL,
        )

    def accept(self) -> Optional['_PipeConnection']:
        import _winapi

        handle = self._next
        try:
            _winapi.ConnectNamedPipe(handle, False)
        except OSError as error:
            if error.winerror != 535:  # ERROR_PIPE_CONNECTED: it was there first
                _winapi.CloseHandle(handle)
                self._next = self._create()
                return None
        if self._closed:
            _winapi.CloseHandle(handle)
            return None
        self._next = self._create()
        return _PipeConnection(handle)

    def close(self) -> None:
        self._closed = True
        try:
            # Wakes accept().
            os.close(os.open(self.address, os.O_RDWR | getattr(os, 'O_BINARY', 0)))
        except OSError:
            pass


class _PipeConnection:
    ffmpeg_stdout = subprocess.PIPE

    def __init__(self, handle: int) -> None:
        self._handle = handle

    def read_line(self) -> str:
        import _winapi

        line = b''
        while not line.endswith(b'\n') and len(line) < 64:
            line += _winapi.ReadFile(self._handle, 1)[0]
        return line.decode('ascii', 'replace').strip()

    def is_open(self) -> bool:
        import _winapi

        try:
            _winapi.PeekNamedPipe(self._handle, 0)
            return True
        except OSError:
            return False

    def pump(self, process: Any) -> bool:
        data = process.stdout.read1(_CHUNK)
        if data:
            self.send(data)
            return True
        process.wait()
        return False

    def send(self, data: bytes) -> None:
        import _winapi

        view = memoryview(data)
        while view:
            view = view[_winapi.WriteFile(self._handle, bytes(view))[0]:]

    def close(self) -> None:
        import _winapi

        _winapi.CloseHandle(self._handle)
