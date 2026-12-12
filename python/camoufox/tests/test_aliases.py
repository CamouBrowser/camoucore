"""camoucore.camoucat, Camoufox under the name it is moving to, is this
launcher: the same module objects, never a second copy
(camoucore.launcher.alias)."""

import importlib
import pkgutil
import subprocess
import sys

import pytest

import camoucore.camoufox as launcher
from camoucore.camoufox.product import PRODUCT

MODULES = sorted(
    {m.name for m in pkgutil.iter_modules(launcher.__path__) if m.name != '__main__'} | {'__version__'}
)


@pytest.fixture(params=PRODUCT.aliases)
def alias(request):
    return importlib.import_module(f'camoucore.{request.param}')


def test_camoucat_is_an_alias():
    assert 'camoucat' in PRODUCT.aliases


def test_the_alias_exports_what_the_launcher_does(alias):
    assert alias.__all__ == launcher.__all__
    assert all(getattr(alias, name) is getattr(launcher, name) for name in launcher.__all__)


@pytest.mark.parametrize('module', MODULES)
def test_every_module_is_the_launchers_own(alias, module):
    real = importlib.import_module(f'camoucore.camoufox.{module}')
    assert importlib.import_module(f'{alias.__name__}.{module}') is real
    assert getattr(alias, module) is real
    # Imported through the alias, it keeps its own spec, so its lazy relative
    # imports and importlib.reload still resolve in camoucore.camoufox.
    assert real.__spec__.name == real.__name__


def test_nothing_is_loaded_twice_under_the_alias(alias):
    for module in MODULES:
        importlib.import_module(f'{alias.__name__}.{module}')
    prefix = alias.__name__ + '.'
    assert not [m for m in sys.modules if m.startswith(prefix) and sys.modules[m].__name__ == m
                and m != prefix + '__main__']


def test_a_module_the_launcher_lacks_is_not_found(alias):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f'{alias.__name__}.virtdisplay')


def test_python_dash_m_runs_the_cli(alias):
    result = subprocess.run([sys.executable, '-m', alias.__name__, '--help'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'fetch' in result.stdout
