"""The launch prepares the Linux profile directory before anything else.
Preparing it is camoucore's: python/core/tests/test_profile_directory.py."""

import pytest

from camoucore.camouwolf import utils


def test_launch_preflight_runs_before_fingerprint_generation(monkeypatch):
    class PreflightReached(Exception):
        pass

    def stop_at_preflight(env):
        raise PreflightReached

    monkeypatch.setattr(utils, "ensure_browser_profile_dir", stop_at_preflight)
    with pytest.raises(PreflightReached):
        utils.launch_options(env={"HOME": "/read-only"})
