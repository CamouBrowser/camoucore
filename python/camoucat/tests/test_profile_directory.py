"""The launch prepares the Linux profile directory, named after the build it
launches, before it draws the identity. Preparing it is camoucore's:
python/core/tests/test_profile_directory.py."""

import pytest

from camoucore.camoucat import utils


def test_launch_preflight_runs_before_fingerprint_generation(monkeypatch):
    class PreflightReached(Exception):
        pass

    def stop_at_preflight(env, executable):
        assert executable == '/opt/camoufox/camoufox-bin'
        raise PreflightReached

    monkeypatch.setattr(utils, "ensure_browser_profile_dir", stop_at_preflight)
    with pytest.raises(PreflightReached):
        utils.launch_options(env={"HOME": "/read-only"}, executable_path='/opt/camoufox/camoufox-bin')
