import importlib.util as _importlib_util
from pathlib import Path as _Path

import pytest as _pytest

# This suite tests this checkout, so camoucore must be installed from it,
# editable (`pip install -e python`): another install would pass or fail for
# code that is not this commit's, here and in every interpreter a test starts.
_PYTHON = _Path(__file__).resolve().parents[2]
for _name, _part in (('camoucore', 'core'),):
    _spec = _importlib_util.find_spec(_name)
    _where = _Path(_spec.origin).resolve().parent if _spec and _spec.origin else None
    if _where != _PYTHON / _part / 'src':
        raise _pytest.UsageError(
            f'{_name} imports from {_where}, not {_PYTHON / _part / "src"}: run `pip install -e {_PYTHON}` first'
        )

import os
from pathlib import Path

import pytest

from camoucore import CHROMIUM, Product

TESTS_DIR = Path(__file__).resolve().parent

# Tests that start another interpreter can import PRODUCT from here.
os.environ['PYTHONPATH'] = os.pathsep.join(filter(None, (str(TESTS_DIR), os.environ.get('PYTHONPATH'))))

# A launcher for the tests to be: camoucore code never names a real one.
PRODUCT = Product('camoutest', 'Camoutest', CHROMIUM, package=TESTS_DIR / 'launcher')


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    """No test reaches the real desktop or reads the runner's overrides."""
    for name in ('DISPLAY', 'WAYLAND_DISPLAY'):
        monkeypatch.delenv(name, raising=False)
    for key in ('VIRTUAL_DISPLAY_SIZE', 'VIRTUAL_DISPLAY_COMPOSITE'):
        monkeypatch.delenv(PRODUCT.env_var(key), raising=False)


@pytest.fixture(params=[('camoutestfox', 'FIREFOX'), ('camoutestwolf', 'CHROMIUM')], ids=['firefox', 'chromium'])
def launcher(request, tmp_path, monkeypatch):
    """A launcher's pkgman and multiversion (launchers.py), for a Firefox and a Chromium launcher.
    HOME is tmp_path/home, so an install's profile directory is made there."""
    import camoucore
    from launchers import bind

    name, engine = request.param
    (tmp_path / 'home').mkdir()
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    return bind(tmp_path, name, getattr(camoucore, engine))
