"""The wrapper contract: RELEASING.md, "The wrapper packages", says what the
browser repository's `camoucat` package must contain so that `import camoucat`
and `camoucat` on the command line are the launcher in camoucore. This builds
that wrapper exactly as documented, in a temporary directory, and checks it,
once for each name the launcher is published under: `camoucat`, and
`camoufox`, its old name, whose wrapper depends on the `camoucat` one and
warns once that the launcher is now Camoucat.

The twin is python/camouwolf/tests/test_wrapper_contract.py.
"""

import importlib
import json
import os
import pkgutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import camoucore.camoucat as impl
from camoucore.camoucat.product import PRODUCT

NAMES = (PRODUCT.name, *PRODUCT.aliases)
PACKAGE = Path(__file__).resolve().parents[2]
# The wrapper's __init__.py, which every browser repository carries byte for
# byte (their ci/check_no_driver.py checks).
WRAPPER_INIT = PACKAGE.parent / 'browser-ci' / 'src' / 'camou_browser_ci' / 'wrapper-init.py'

PIN = {
    'tag': 'v150.0.2-beta.25',
    'repo': 'wrapper/test',
    'repo_name': 'wrapper',
    'version': '150.0.2',
    'build': 'beta.25',
}


def public_modules() -> list:
    """Every module a user can import: no leading underscore, plus __version__."""
    names = {m.name for m in pkgutil.iter_modules(impl.__path__) if not m.name.startswith('_')}
    return sorted(names | {'__version__'})


def build_wrapper(root: Path, name: str) -> None:
    """The wrapper package, file for file as RELEASING.md describes it. An
    old name's wrapper ships no pin: the launcher's own wrapper, which it
    depends on, does."""
    package = root / name
    package.mkdir()
    (package / '__init__.py').write_bytes(WRAPPER_INIT.read_bytes())
    (package / '__main__.py').write_text(textwrap.dedent(f'''\
        from camoucore.{name}.__main__ import cli

        if __name__ == "__main__":
            cli()
    '''))
    if name != PRODUCT.name:
        build_wrapper(root, PRODUCT.name)
        return
    pin = root / f'{name}_pin'
    pin.mkdir()
    (pin / '__init__.py').write_text('')
    (pin / 'browser-pin.json').write_text(json.dumps(PIN))


@pytest.fixture(params=NAMES)
def wrapper(request, tmp_path):
    build_wrapper(tmp_path, request.param)
    env = dict(os.environ)
    env['PYTHONPATH'] = str(tmp_path)
    return tmp_path, env, request.param


CHECK = '''
import importlib, json, sys
LAUNCHER = sys.argv[2]
wrapper = importlib.import_module(LAUNCHER)
impl = importlib.import_module("camoucore." + LAUNCHER)

modules = json.loads(sys.argv[1])
for name in modules:
    alias = importlib.import_module(LAUNCHER + "." + name)
    real = importlib.import_module("camoucore.camoucat." + name)
    assert alias is real, name
    # Importing it under the wrapper's name leaves its spec camoucore's.
    assert real.__spec__.name == "camoucore.camoucat." + name, (name, real.__spec__.name)
    assert importlib.import_module("camoucore." + LAUNCHER + "." + name) is real, name
    assert getattr(wrapper, name) is real, name

sync_api = importlib.import_module(LAUNCHER + ".sync_api")
assert sync_api.NewBrowser is impl.sync_api.NewBrowser
assert wrapper.utils is impl.utils
assert wrapper.__all__ == impl.__all__
assert all(getattr(wrapper, name) is getattr(impl, name) for name in impl.__all__)
# One copy of each module: nothing was loaded twice under the wrapper's name.
assert not [m for m in sys.modules if m.startswith(LAUNCHER + ".") and sys.modules[m].__name__ == m]
# A module camoucore does not have is an ImportError that says where to look.
try:
    importlib.import_module(LAUNCHER + ".virtdisplay")
except ModuleNotFoundError as err:
    assert "imported from camoucore itself" in str(err), err
else:
    raise AssertionError(LAUNCHER + ".virtdisplay imported")

print(impl.browser_pin.pin_file())
print(impl.browser_pin.load_pin().tag)
'''


def test_the_wrapper_is_the_launcher(wrapper):
    root, env, name = wrapper
    result = subprocess.run(
        [sys.executable, '-c', CHECK, json.dumps(public_modules()), name],
        env=env, cwd=root, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    pin_file, tag = result.stdout.split()
    # The wrapper's pin wins over the driver's own.
    assert Path(pin_file) == root / f'{PRODUCT.name}_pin' / 'browser-pin.json'
    assert tag == PIN['tag']
    assert renamed_warnings(result.stderr) == (0 if name == PRODUCT.name else 1), result.stderr


def test_python_dash_m_runs_the_cli(wrapper):
    root, env, name = wrapper
    result = subprocess.run(
        [sys.executable, '-m', name, '--help'], env=env, cwd=root, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert 'fetch' in result.stdout
    assert renamed_warnings(result.stderr) == (0 if name == PRODUCT.name else 1), result.stderr


def renamed_warnings(stderr: str) -> int:
    """How many times a run warned that the launcher has a new name."""
    return stderr.count(f'FutureWarning: Camoufox is now {PRODUCT.title}.')


@pytest.mark.parametrize('name', NAMES)
def test_the_console_script_target_is_the_cli(name):
    # The wrapper's console script is `<name> = "camoucore.<name>.__main__:cli"`.
    from camoucore.camoucat.__main__ import cli

    assert importlib.import_module(f'camoucore.{name}.__main__').cli is cli
