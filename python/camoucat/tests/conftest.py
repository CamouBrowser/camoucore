import importlib.util as _importlib_util
from pathlib import Path as _Path

import pytest as _pytest

# This suite tests this checkout, so camoucore must be installed from it,
# editable (`pip install -e python`): another install would pass or fail for
# code that is not this commit's, here and in every interpreter a test starts.
_PYTHON = _Path(__file__).resolve().parents[2]
for _name, _part in (('camoucore', 'core'), ('camoucore.camoucat', 'camoucat')):
    _spec = _importlib_util.find_spec(_name)
    _where = _Path(_spec.origin).resolve().parent if _spec and _spec.origin else None
    if _where != _PYTHON / _part / 'src':
        raise _pytest.UsageError(
            f'{_name} imports from {_where}, not {_PYTHON / _part / "src"}: run `pip install -e {_PYTHON}` first'
        )

from pathlib import Path

import pytest

# A snapshot of the newest released browser's properties.json (browser/settings/
# in the browser repository, at its release tag), refreshed when a release adds a
# key. The launcher may write only keys a released browser reads.
SETTINGS = Path(__file__).resolve().parent / 'data'


@pytest.fixture(autouse=True)
def no_host_gpu_probe(monkeypatch):
    """launch_options launches the browser to read the host's GPU when an
    identity claims the host's OS. This suite has no browser, and its results
    must not depend on the machine running it, so the host reads as having no
    WebGL. Tests of the probe's consumers patch it themselves."""
    from camoucore.camoucat import utils

    monkeypatch.setattr(utils, 'host_gpu', lambda *args: None)


@pytest.fixture(autouse=True)
def properties_of_this_checkout(monkeypatch):
    """launch_options reads properties.json from the installed build. This
    suite runs without a browser, so it reads the snapshot in tests/data; the
    integration tests read the released browser's own."""
    from camoucore.camoucat import utils

    load = utils._load_properties
    monkeypatch.setattr(
        utils, '_load_properties', lambda path=None: load(path or SETTINGS / 'camoucat-bin')
    )


@pytest.fixture(autouse=True)
def strict_config(monkeypatch):
    """Every launch in this suite validates strictly against the snapshot, so a
    writer for a key no released browser reads fails here, not only in the
    integration job. A test of the lenient default unsets it."""
    monkeypatch.setenv('CAMOUCAT_STRICT_CONFIG', '1')


@pytest.fixture(autouse=True)
def no_telemetry_or_user_defaults(monkeypatch, tmp_path):
    """Launches in this suite report nothing, and read the packaged defaults
    alone, not the defaults file of whoever runs it. The tests of either set
    their own."""
    monkeypatch.setenv('CAMOUCAT_TELEMETRY', '0')
    monkeypatch.setenv('CAMOUCAT_DEFAULTS', str(tmp_path / 'no-user-defaults.json'))
