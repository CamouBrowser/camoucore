"""The host GPU probe's deadline, and what it says when the deadline passes.

The 30 s were a constant, a slow or loaded machine has needed nearly all of
them, and a Windows launch that ran out was told to check its X display
(camoucore#30).
"""

from types import SimpleNamespace

import pytest

from camoucore import FIREFOX, Product
from camoucore.launcher import host_rendering
from camoucore.launcher.host_rendering import (
    HOST_GPU_PROBE_TIMEOUT_S,
    probe_host_gpu,
    probe_timeout,
    probe_timeout_message,
)

ENV_VAR = "CAMOUTEST_GPU_PROBE_TIMEOUT_S"


@pytest.fixture
def product(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    return Product("camoutest", "Camoutest", FIREFOX, package=tmp_path)


def test_the_probe_has_thirty_seconds_unless_the_launcher_says_otherwise(product):
    assert HOST_GPU_PROBE_TIMEOUT_S == 30
    assert probe_timeout(product) == 30
    assert probe_timeout(product, 5) == 5


@pytest.mark.parametrize("value, seconds", [("120", 120), (" 45.5 ", 45.5), ("", 30)])
def test_the_environment_overrides_the_timeout(product, monkeypatch, value, seconds):
    monkeypatch.setenv(ENV_VAR, value)
    assert probe_timeout(product) == seconds


@pytest.mark.parametrize("value", ["soon", "0", "-3", "inf", "nan"])
def test_a_timeout_that_is_not_a_positive_number_is_refused(product, monkeypatch, value):
    monkeypatch.setenv(ENV_VAR, value)
    with pytest.raises(ValueError, match=f"{ENV_VAR} must be a number of seconds above 0"):
        probe_timeout(product)


def test_a_timeout_on_linux_names_the_x_display_and_the_setting(product, monkeypatch):
    monkeypatch.setattr(host_rendering, "OS_NAME", "lin")
    message = probe_timeout_message(product, 30.0, "/opt/browser", {"DISPLAY": ":99"})
    assert message.startswith("Host GPU probe timed out after 30 s while launching /opt/browser (DISPLAY=:99). ")
    assert "Check that the display accepts X connections." in message
    assert ENV_VAR in message


@pytest.mark.parametrize("os_name, env", [("win", {"DISPLAY": ":0"}), ("mac", {"DISPLAY": ":0"}), ("lin", {})])
def test_a_timeout_names_no_x_display_where_the_browser_uses_none(product, monkeypatch, os_name, env):
    monkeypatch.setattr(host_rendering, "OS_NAME", os_name)
    message = probe_timeout_message(product, 120.0, "/opt/browser", env)
    assert message.startswith("Host GPU probe timed out after 120 s while launching /opt/browser. ")
    assert "X connections" not in message and "DISPLAY" not in message
    assert ENV_VAR in message


def test_the_probe_runs_under_the_environments_timeout(product, monkeypatch, tmp_path):
    (tmp_path / "hung_probe.py").write_text("import time\ntime.sleep(600)\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv(ENV_VAR, "0.5")
    with pytest.raises(TimeoutError, match=rf"timed out after 0\.5 s .*{ENV_VAR}"):
        probe_host_gpu(product, "hung_probe", {"executable_path": "/opt/browser", "env": {}}, 600)


def test_the_child_is_told_the_timeout_for_its_own_launch(product, monkeypatch, tmp_path):
    """Playwright ends a launch after 30 s of its own, which a probe given
    longer has to outlast."""
    (tmp_path / "echo_probe.py").write_text(
        "import json, sys\nrequest = json.load(sys.stdin)\njson.dump(['timeout', request['timeout']], sys.stdout)\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv(ENV_VAR, "120")
    assert probe_host_gpu(product, "echo_probe", {"executable_path": "/opt/browser", "env": {}}, 30) == (
        "timeout",
        120,
    )


def test_a_child_that_fails_after_the_deadline_ran_out_of_time(product, monkeypatch, tmp_path):
    """The child's launch has the probe's seconds on a clock started later;
    when it gives up before the parent has noticed the deadline, that is
    still the timeout, not a browser that failed to start."""
    (tmp_path / "failing_probe.py").write_text("import sys\nsys.exit('Timeout 30000ms exceeded')\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    request = {"executable_path": "/opt/browser", "env": {}}
    with pytest.raises(RuntimeError, match="(?s)Host GPU probe failed .*Timeout 30000ms exceeded"):
        probe_host_gpu(product, "failing_probe", request, 30)

    clock = iter([0.0, 30.0])
    monkeypatch.setattr(host_rendering, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(TimeoutError, match="timed out after 30 s "):
        probe_host_gpu(product, "failing_probe", request, 30)
