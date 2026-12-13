"""
camoucore.launcher.server: a launcher's browser served by launchServer.js in
the Node runtime of Playwright's driver.

Regression cover for #656: `python -m camoufox server` broke on Playwright
1.60, which bundled away the private `lib/browserServerImpl.js` that
launchServer.js reached into. The script tests pin the invariants the fix
relies on, so the next time Playwright reshuffles its internals this fails in
CI rather than in a user's terminal.

These need Playwright's driver (a dependency) but never download or launch a
browser. Each runs for both engines; a launcher's own tests cover its binding
(python/<launcher>/tests/test_server.py).
"""

import base64
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

import pytest

from camoucore import CHROMIUM, FIREFOX, Product
from camoucore.compact_json import dumps
from camoucore.launcher import server
from camoucore.launcher.server import LAUNCH_SCRIPT, Server, get_nodejs

ENGINES = pytest.mark.parametrize("engine", ["firefox", "chromium"])


class _GpuDisplay:
    pass


def _server(engine="firefox", **hooks):
    product = Product(
        f"camoutest{engine}", "Camoutest", FIREFOX if engine == "firefox" else CHROMIUM,
        package=Path("/nonexistent/camoutest"),
    )
    defaults = dict(
        launch_options=lambda **kwargs: {},
        start_virtual_display=lambda headless, debug, kwargs: (None, headless),
        driven_channels=lambda humanize: [],
        gpu_display=_GpuDisplay,
        prove_gpu=lambda browser, display: None,
    )
    return Server(product, **{**defaults, **hooks})


# Anything on the driver's private lib/ path is fair game for Playwright to
# move between releases; only the package entrypoint is a supported contract.
MODULE_ERRORS = ("Cannot find module", "MODULE_NOT_FOUND")


def _driver_package() -> Path:
    return Path(get_nodejs()).parent / "package"


def _read_until(process, expected: str, timeout: float = 5) -> str:
    lines = queue.Queue()

    def read_stdout():
        for line in process.stdout:
            lines.put(line)

    threading.Thread(target=read_stdout, daemon=True).start()
    output = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=deadline - time.monotonic())
        except queue.Empty:
            break
        output.append(line)
        if expected in line:
            return "".join(output)
    raise AssertionError(f"Did not receive {expected!r}; stdout was {''.join(output)!r}")


@ENGINES
def test_driver_entrypoint_exposes_launch_server(engine):
    # launchServer.js calls playwright[engine].launchServer() through the
    # driver's entrypoint. The driver is a bundled copy of playwright-core, so
    # this is public API -- but assert it rather than assume it, since the whole
    # bug was an assumption about driver layout going stale.
    nodejs = get_nodejs()
    result = subprocess.run(
        [
            nodejs,
            "-e",
            "const pw = require(process.argv[1]);"
            "console.log(typeof pw[process.argv[2]].launchServer)",
            str(_driver_package() / "index.js"),
            engine,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "function", result.stdout


@ENGINES
def test_launch_script_resolves_driver_against_installed_playwright(engine):
    # The #656 symptom exactly: launchServer.js died at require() time with
    # MODULE_NOT_FOUND before it ever read its config. Drive the real script
    # with a config pointing at a binary that does not exist -- reaching a
    # browser-launch failure proves require() and config parsing both worked.
    nodejs = get_nodejs()
    package = _driver_package()
    result = subprocess.run(
        [nodejs, str(LAUNCH_SCRIPT), str(package), engine],
        input=base64.b64encode(
            dumps({"executablePath": "/nonexistent/browser-bin"}).encode('utf-8')
        ).decode(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined = result.stdout + result.stderr
    for error in MODULE_ERRORS:
        assert error not in combined, f"driver failed to resolve:\n{combined}"
    assert "Launching server..." in combined, combined
    assert "executable doesn't exist" in combined, combined


@ENGINES
def test_launch_script_closes_server_gracefully(tmp_path, engine):
    driver = tmp_path / "driver"
    driver.mkdir()
    close_marker = tmp_path / "closed"
    (driver / "index.js").write_text(
        "const fs = require('fs');\n"
        f"module.exports = {{ {engine}: {{ launchServer: async () => ({{\n"
        "  wsEndpoint: () => 'ws://test-server',\n"
        "  close: async () => fs.writeFileSync(process.env.CLOSE_MARKER, 'closed')\n"
        "}) } };\n"
    )
    env = os.environ.copy()
    env["CLOSE_MARKER"] = str(close_marker)
    process = subprocess.Popen(
        [get_nodejs(), str(LAUNCH_SCRIPT), str(driver), engine],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert process.stdin is not None
    try:
        config = base64.b64encode(dumps({}).encode('utf-8')).decode()
        midpoint = len(config) // 2
        process.stdin.write(config[:midpoint])
        process.stdin.flush()
        process.stdin.write(config[midpoint:] + "\nignored-after-first-frame\n")
        process.stdin.flush()

        output = _read_until(process, "ws://test-server")
        assert "Launching server..." in output
        assert process.poll() is None
        assert not close_marker.exists()

        process.stdin.close()
        assert process.wait(timeout=5) == 0
        assert close_marker.read_text() == "closed"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if not process.stdin.closed:
            process.stdin.close()


@pytest.mark.parametrize(
    ("destroy_argument", "expected_returncode"),
    [("", 0), ("new Error('control stream failed')", 1)],
)
@ENGINES
def test_launch_script_closes_server_on_stdin_close_or_error(
    tmp_path, destroy_argument, expected_returncode, engine
):
    driver = tmp_path / "driver"
    driver.mkdir()
    close_marker = tmp_path / "closed"
    (driver / "index.js").write_text(
        "const fs = require('fs');\n"
        f"module.exports = {{ {engine}: {{ launchServer: async () => {{\n"
        f"  setTimeout(() => process.stdin.destroy({destroy_argument}), 25);\n"
        "  return {\n"
        "    wsEndpoint: () => 'ws://test-server',\n"
        "    close: async () => fs.writeFileSync(process.env.CLOSE_MARKER, 'closed')\n"
        "  };\n"
        "} } };\n"
    )
    env = os.environ.copy()
    env["CLOSE_MARKER"] = str(close_marker)
    process = subprocess.Popen(
        [get_nodejs(), str(LAUNCH_SCRIPT), str(driver), engine],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert process.stdin is not None
    try:
        config = base64.b64encode(dumps({}).encode('utf-8')).decode()
        process.stdin.write(config + "\n")
        process.stdin.flush()
        _read_until(process, "ws://test-server")

        assert process.wait(timeout=5) == expected_returncode
        assert close_marker.read_text() == "closed"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if not process.stdin.closed:
            process.stdin.close()


@pytest.mark.parametrize("interrupt_at", ["write", "flush"])
@ENGINES
def test_launch_server_reaps_child_when_sending_config_is_interrupted(
    monkeypatch, interrupt_at, engine
):
    class InterruptingStdin:
        def __init__(self):
            self.closed = False

        def write(self, data):
            if interrupt_at == "write":
                raise KeyboardInterrupt
            return len(data)

        def flush(self):
            if interrupt_at == "flush":
                raise KeyboardInterrupt

        def close(self):
            self.closed = True

    class FakeProcess:
        def __init__(self):
            self.stdin = InterruptingStdin()
            self.returncode = None
            self.wait_timeouts = []
            self.terminated = False
            self.killed = False

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.wait_timeouts.append(timeout)
            self.returncode = 0
            return 0

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

    process = FakeProcess()
    monkeypatch.setattr(server, "get_nodejs", lambda: "/node")
    monkeypatch.setattr(server.subprocess, "Popen", lambda *args, **kwargs: process)

    with pytest.raises(KeyboardInterrupt):
        _server(engine).launch_server()

    assert process.stdin.closed
    assert process.wait_timeouts == [15]
    assert not process.terminated
    assert not process.killed


@ENGINES
def test_launch_server_surfaces_child_exit_instead_of_pipe_error(tmp_path, engine):
    # The traceback in #656 was masked twice over: node died, then writing the
    # config to its dead stdin raised BrokenPipeError (EINVAL on Windows),
    # burying the real cause. launch_server() must report the child's exit.
    script = tmp_path / "dies_immediately.js"
    script.write_text("process.exit(3);\n")

    # Oversized so the write cannot fit in the pipe buffer and must hit the
    # closed pipe -- otherwise a small config lands in the buffer and the
    # regression stays invisible.
    served = _server(engine, launch_options=lambda **kwargs: {"pad": "x" * 500_000})
    served.script = script

    with pytest.raises(RuntimeError) as excinfo:
        served.launch_server()

    assert "3" in str(excinfo.value), str(excinfo.value)


@ENGINES
def test_a_served_gpu_display_is_proved_on_the_printed_endpoint(monkeypatch, capsys, engine):
    # The server's browser runs in Node, so the GPU check connects to the
    # endpoint launchServer.js prints, and the output still reaches the user.
    import io

    import playwright.sync_api

    connected = []

    class FakePlaywright:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def __getattr__(self, name):
            # Only the launcher's engine is a browser type it connects with.
            assert name == engine, name
            return self

        def connect(self, endpoint):
            connected.append(endpoint)
            return self

        def close(self):
            connected.append("closed")

    proved = []
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", FakePlaywright)

    class Process:
        stdout = io.StringIO(
            "Launching server...\n"
            "Websocket endpoint:\x1b[93m ws://localhost:4242/abc \x1b[0m\n"
            "after\n"
        )

    display = object()
    _server(engine, prove_gpu=lambda browser, display: proved.append(display))._prove_served_gpu(Process(), display)

    assert connected == ["ws://localhost:4242/abc", "closed"]
    assert proved == [display]
    assert "ws://localhost:4242/abc" in capsys.readouterr().out


@ENGINES
def test_the_server_runs_the_launchers_engine(monkeypatch, engine):
    popen = []

    class Process:
        stdin = open(os.devnull, "w")
        returncode = 0

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(server, "get_nodejs", lambda: "/node")
    monkeypatch.setattr(server.subprocess, "Popen", lambda args, **kwargs: popen.append(args) or Process())
    with pytest.raises(RuntimeError):
        _server(engine).launch_server()
    assert popen == [["/node", str(LAUNCH_SCRIPT), str(Path("/package")), engine]]


@ENGINES
@pytest.mark.parametrize("option", ["persistent_context", "user_data_dir"])
def test_a_persistent_context_is_refused_in_the_launchers_words(engine, option):
    with pytest.raises(ValueError) as excinfo:
        _server(engine).launch_server(**{option: "/tmp/profile"})
    assert str(excinfo.value) == (
        f"launch_server() does not support {option!r}: Playwright cannot serve a persistent context "
        "over a websocket endpoint. Use Camoutest(persistent_context=True, ...) in-process instead."
    )


@ENGINES
def test_humanize_is_refused_with_the_launchers_attach(engine):
    served = _server(engine, driven_channels=lambda humanize: ["mouse"] if humanize else [])
    with pytest.raises(ValueError, match=rf"call camoutest{engine}\.humanize\.attach\(browser, humanize, os\)"):
        served.launch_server(humanize=True)


def test_the_launchers_preparation_runs_before_anything_reads_the_options():
    seen = {}

    def launch_options(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop")

    served = _server(launch_options=launch_options, prepare=lambda kwargs: {**kwargs, "persistent_context": None, "filled": 1})
    with pytest.raises(RuntimeError, match="stop"):
        served.launch_server(headless=True)
    assert seen == {"headless": True, "filled": 1}
