"""Camoucat was Camoufox. camoucore.camoufox is this launcher under its old
name: the same module objects, never a second copy, with one warning naming
the new package (camoucore.launcher.alias). What an install made under the
old name has is still found: python/core/tests/test_product.py and
test_launch_files.py."""

import importlib
import importlib.util
import pkgutil
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

import camoucore.camoucat as launcher
from camoucore.camoucat.product import PRODUCT

MODULES = sorted(
    {m.name for m in pkgutil.iter_modules(launcher.__path__) if m.name != '__main__'} | {'__version__'}
)
ROOT = Path(__file__).resolve().parents[3]


def import_alias(name):
    """camoucore.<name>, imported afresh, and the warnings the import raised."""
    sys.modules.pop(f'camoucore.{name}', None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        module = importlib.import_module(f'camoucore.{name}')
    return module, caught


@pytest.fixture(params=PRODUCT.aliases)
def alias(request):
    return import_alias(request.param)[0]


def test_camoufox_is_camoucats_old_name():
    assert PRODUCT.name == 'camoucat'
    assert PRODUCT.aliases == ('camoufox',)


@pytest.mark.parametrize('name', PRODUCT.aliases)
def test_importing_the_old_name_warns_once_naming_the_new_package(name):
    _, caught = import_alias(name)
    renamed = [w for w in caught if issubclass(w.category, FutureWarning)]
    assert len(renamed) == 1, [str(w.message) for w in caught]
    message = str(renamed[0].message)
    assert message.startswith('Camoufox is now Camoucat.')
    assert 'Install the `camoucat` package' in message
    assert 'CAMOUCAT_*' in message


def test_the_alias_exports_what_the_launcher_does(alias):
    assert alias.__all__ == launcher.__all__
    assert all(getattr(alias, name) is getattr(launcher, name) for name in launcher.__all__)


def test_the_old_class_names_are_the_new_classes():
    assert launcher.Camoufox is launcher.Camoucat
    assert launcher.AsyncCamoufox is launcher.AsyncCamoucat
    assert launcher.exceptions.CamoufoxNotInstalled is launcher.exceptions.CamoucatNotInstalled
    assert launcher.pkgman.CamoufoxFetcher is launcher.pkgman.CamoucatFetcher


@pytest.mark.parametrize('module', MODULES)
def test_every_module_is_the_launchers_own(alias, module):
    real = importlib.import_module(f'camoucore.camoucat.{module}')
    assert importlib.import_module(f'{alias.__name__}.{module}') is real
    assert getattr(alias, module) is real
    # Imported through the alias, it keeps its own spec, so its lazy relative
    # imports and importlib.reload still resolve in camoucore.camoucat.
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


def test_python_dash_m_runs_the_cli_and_warns(alias):
    result = subprocess.run([sys.executable, '-m', alias.__name__, '--help'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'fetch' in result.stdout
    assert result.stderr.count('FutureWarning: Camoufox is now Camoucat.') == 1, result.stderr


def test_ci_finds_a_release_under_the_old_name():
    """scripts/browser-release.py resolves the newest browser release without
    camoucore installed, so it lists the aliases itself."""
    spec = importlib.util.spec_from_file_location('browser_release', ROOT / 'scripts' / 'browser-release.py')
    browser_release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(browser_release)
    assert browser_release.ALIASES[PRODUCT.name] == PRODUCT.aliases
