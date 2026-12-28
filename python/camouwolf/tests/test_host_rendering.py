"""The host GPU probe's deadline is the launcher's own setting (camoucore#30)."""

import time
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest

from camoucore.camouwolf import host_rendering
from camoucore.camouwolf.host_rendering import host_gpu


def test_a_probe_that_never_answers_times_out_at_the_environments_deadline(tmp_path, monkeypatch):
    browser = tmp_path / "chrome"
    browser.write_text("#!/bin/sh\nexec sleep 600\n")
    browser.chmod(0o755)
    monkeypatch.setenv("CAMOUWOLF_GPU_PROBE_TIMEOUT_S", "5")
    with pytest.raises(TimeoutError, match=r"timed out after 5 s .*CAMOUWOLF_GPU_PROBE_TIMEOUT_S"):
        host_gpu(str(browser), True, {}, ())


def test_the_probes_launch_has_the_probes_seconds(monkeypatch):
    """Playwright ends a launch after 30 s of its own, which would end a probe
    that CAMOUWOLF_GPU_PROBE_TIMEOUT_S gave longer."""
    browser = mock.MagicMock()
    browser.new_page.return_value.evaluate.return_value = ["Vendor", "Renderer"]
    playwright = mock.MagicMock()
    playwright.return_value.__enter__.return_value.chromium.launch.return_value = browser
    monkeypatch.setattr("playwright.sync_api.sync_playwright", playwright)

    assert host_rendering._read_host_gpu("/opt/browser", True, {}, [], 120.0) == ["Vendor", "Renderer"]
    launch = playwright.return_value.__enter__.return_value.chromium.launch
    assert launch.call_args.kwargs["timeout"] == 120_000
    browser.close.assert_called_once()


def test_browsers_opened_at_the_same_time_share_one_probe(monkeypatch):
    probes = []

    def probe(*_):
        probes.append(1)
        time.sleep(0.05)
        return ("Vendor", "Renderer")

    monkeypatch.setattr(host_rendering, "probe_host_gpu", probe)
    host_rendering._host_gpu.cache_clear()
    try:
        with ThreadPoolExecutor(6) as pool:
            found = list(pool.map(lambda _: host_gpu("/opt/browser", True, {}, ()), range(6)))
    finally:
        host_rendering._host_gpu.cache_clear()
    assert found == [("Vendor", "Renderer")] * 6
    assert len(probes) == 1
