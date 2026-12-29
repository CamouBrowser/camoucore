import importlib.util as _importlib_util
from pathlib import Path as _Path

import pytest as _pytest

# This suite tests this checkout, so camoucore must be installed from it,
# editable (`pip install -e python`): another install would pass or fail for
# code that is not this commit's, here and in every interpreter a test starts.
_PYTHON = _Path(__file__).resolve().parents[2]
for _name, _part in (('camoucore', 'core'), ('camoucore.camouwolf', 'camouwolf')):
    _spec = _importlib_util.find_spec(_name)
    _where = _Path(_spec.origin).resolve().parent if _spec and _spec.origin else None
    if _where != _PYTHON / _part / 'src':
        raise _pytest.UsageError(
            f'{_name} imports from {_where}, not {_PYTHON / _part / "src"}: run `pip install -e {_PYTHON}` first'
        )

import json
import random
import stat
from pathlib import Path
from typing import Optional

import pytest

# The Chromium a test launch claims to be, unless the test says otherwise.
FAKE_VERSION = '152.0.7977.42'
FAKE_RELEASE = 'alpha.1'


def make_bundle(directory: Path, version: str = FAKE_VERSION, release: str = FAKE_RELEASE,
                interface: Optional[int] = None) -> Path:
    """A browser bundle with no browser in it: the files launch_options reads
    beside the executable. Returns the executable's path."""
    directory.mkdir(parents=True, exist_ok=True)
    metadata = {'version': version, 'release': release, 'milestone': int(version.split('.')[0])}
    if interface is not None:
        metadata['interface'] = interface
    (directory / 'version.json').write_text(json.dumps(metadata))
    binary = directory / 'camouwolf'
    binary.write_text('#!/bin/sh\nexit 0\n')
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return binary


@pytest.fixture(autouse=True)
def seeded_draws(request):
    """Every identity a test draws comes from Python's `random`, which nothing
    else seeds: unseeded, each run drew other identities (a Windows one on a
    Linux host warns about canvas farbling, so even the warning count changed
    between runs). Each test gets its own stream, the same in every run and
    whatever ran before it; a test that wants a particular draw seeds again."""
    random.seed(request.node.nodeid)


@pytest.fixture(autouse=True)
def host_cores(monkeypatch):
    """The launch reports the host's core count, and a Mac's GPU is drawn to
    fit it, so the identities a test draws depended on the machine running it
    (an Apple Silicon Mac needs 8 cores; CI runners have 4). Tests run as a
    16-core host; a test about the host's count patches it again."""
    from camoucore.camouwolf import fingerprints

    monkeypatch.setattr(fingerprints, 'host_cpu_count', lambda: 16)


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    """No test reaches the real desktop, the network for a browser download, or
    another test's cache: the display variables are removed, the install
    directory is a temporary one, and the host GPU is not probed."""
    for name in ('DISPLAY', 'WAYLAND_DISPLAY', 'CAMOUWOLF_EXECUTABLE_PATH', 'CAMOUWOLF_GPU'):
        monkeypatch.delenv(name, raising=False)
    # No test sends telemetry (one with a fake sender turns it back on), and
    # none reads the user's own defaults file.
    monkeypatch.setenv('CAMOUWOLF_TELEMETRY', '0')
    monkeypatch.delenv('DO_NOT_TRACK', raising=False)
    monkeypatch.setenv('CAMOUWOLF_DEFAULTS', str(tmp_path / 'user-defaults.json'))
    from camoucore.camouwolf import addons, utils

    monkeypatch.setattr(utils, 'INSTALL_DIR', tmp_path / 'cache')
    monkeypatch.setattr(addons, 'ADDONS_DIR', tmp_path / 'cache' / 'addons')
    monkeypatch.setattr(utils, 'warn_if_package_outdated', lambda: None)
    # The fake bundle cannot render, so its canvas is no recorded GPU's.
    monkeypatch.setattr(utils, 'host_gpu', lambda *args: None)


@pytest.fixture(autouse=True)
def os_policy(monkeypatch):
    """What an identity holds is tested on any host, so any OS may be claimed; test_identity_os.py
    replaces this fixture and tests which one may."""
    from camoucore.camouwolf import utils

    real = utils.standard_identity_os
    monkeypatch.setattr(utils, 'check_os_policy', lambda *args: None)
    monkeypatch.setattr(
        utils, 'standard_identity_os',
        lambda os, host, messages, accepted, asked=True: real(os, host, messages, True, asked),
    )


@pytest.fixture
def bundle(tmp_path) -> Path:
    """The executable of a fake browser bundle (see make_bundle)."""
    return make_bundle(tmp_path / 'bundle')


@pytest.fixture
def options(bundle):
    """launch_options() against the fake bundle, without the default addon
    (which is installed by `camouwolf fetch`, not present in a test)."""
    from camoucore.camouwolf import DefaultAddons, launch_options

    def build(**kwargs):
        kwargs.setdefault('executable_path', bundle)
        kwargs.setdefault('exclude_addons', [DefaultAddons.UBO])
        kwargs.setdefault('headless', True)
        return launch_options(**kwargs)

    return build
