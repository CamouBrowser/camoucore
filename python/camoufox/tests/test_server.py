"""
camoufox.server: launch_server() bound to this launcher, with its virtual display.

How the server runs (launchServer.js, the config frame, reaping the child, the
GPU proof) is camoucore's: python/core/tests/test_server.py.
"""

import os

import pytest

from camoucore.launcher import server as core_server
from camoucore.camoufox import server, utils


class _FakeVirtualDisplay:
    instances = []

    def __init__(self, product, debug=None, screen=None):
        self.debug = debug
        self.killed = False
        _FakeVirtualDisplay.instances.append(self)

    def get(self):
        return ":99"

    def kill(self):
        self.killed = True


class _ExitedProcess:
    def __init__(self):
        self.stdin = open(os.devnull, "w")
        self.returncode = 0

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def fake_virtual_display(monkeypatch):
    _FakeVirtualDisplay.instances = []
    monkeypatch.setattr(utils, "VirtualDisplay", _FakeVirtualDisplay)
    monkeypatch.setattr(core_server, "get_nodejs", lambda: "/node")
    return _FakeVirtualDisplay.instances


def test_launch_server_runs_virtual_headless_on_a_virtual_display(
    monkeypatch, fake_virtual_display
):
    # headless='virtual' is a Camoufox() option, not a Playwright one: the
    # server must start Xvfb, launch headful on it, and kill it when the
    # server process exits.
    launched = {}

    def fake_launch_options(**kwargs):
        launched.update(kwargs)
        return {}

    monkeypatch.setattr(server.SERVER, "launch_options", fake_launch_options)
    monkeypatch.setattr(
        core_server.subprocess, "Popen", lambda *args, **kwargs: _ExitedProcess()
    )

    with pytest.raises(RuntimeError):
        server.launch_server(headless="virtual")

    assert len(fake_virtual_display) == 1
    assert launched["headless"] is False
    assert launched["virtual_display"] == ":99"
    assert fake_virtual_display[0].killed


def test_launch_server_kills_virtual_display_when_launch_fails(
    monkeypatch, fake_virtual_display
):
    def failing_launch_options(**kwargs):
        raise ValueError("invalid options")

    monkeypatch.setattr(server.SERVER, "launch_options", failing_launch_options)

    with pytest.raises(ValueError, match="invalid options"):
        server.launch_server(headless="virtual")

    assert len(fake_virtual_display) == 1
    assert fake_virtual_display[0].killed


def test_launch_server_passes_only_launch_options_their_defaults(monkeypatch):
    seen = {}
    monkeypatch.setattr(server.SERVER, "launch_options", lambda **kwargs: seen.update(kwargs) or {})
    monkeypatch.setattr(server.SERVER, "_serve", lambda config, display: None)
    server.launch_server(headless=True)
    assert "persistent_context" not in seen and "telemetry" not in seen
    assert seen["passthrough"] is False


def test_launch_server_refuses_humanize(monkeypatch):
    from camoucore.camoufox.humanize import myuri

    monkeypatch.setattr(server, "launch_options", lambda **_: pytest.fail("launched"))
    with pytest.raises(ValueError, match="launch_server\\(\\) cannot run humanize engines"):
        server.launch_server(humanize={"mouse": myuri()})
