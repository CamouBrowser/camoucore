"""The wrapper contract: RELEASING.md, "The wrapper packages", says what the
browser repository's `camouwolf` package must contain so that `import camouwolf`
and `camouwolf` on the command line keep meaning what they meant before the
launcher moved into camoucore. This builds that wrapper exactly as documented,
in a temporary directory, and checks it.

The twin is python/camoucat/tests/test_wrapper_contract.py.
"""

import json
import os
import pkgutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import camoucore.camouwolf as impl

LAUNCHER = 'camouwolf'
PACKAGE = Path(__file__).resolve().parents[2]
# The wrapper's __init__.py, which every browser repository carries byte for
# byte (their ci/check_no_driver.py checks).
WRAPPER_INIT = PACKAGE.parent / 'browser-ci' / 'src' / 'camou_browser_ci' / 'wrapper-init.py'

PIN = {
    'tag': 'v152.0.7977.42-alpha.1',
    'repo': 'wrapper/test',
    'repo_name': 'wrapper',
    'version': '152.0.7977.42',
    'build': 'alpha.1',
}


def public_modules() -> list:
    """Every module a user can import: no leading underscore, plus __version__."""
    names = {m.name for m in pkgutil.iter_modules(impl.__path__) if not m.name.startswith('_')}
    return sorted(names | {'__version__'})


def build_wrapper(root: Path) -> None:
    """The wrapper package, file for file as RELEASING.md describes it."""
    package = root / LAUNCHER
    package.mkdir()
    (package / '__init__.py').write_bytes(WRAPPER_INIT.read_bytes())
    (package / '__main__.py').write_text(textwrap.dedent(f'''\
        from camoucore.{LAUNCHER}.__main__ import cli

        if __name__ == "__main__":
            cli()
    '''))
    pin = root / f'{LAUNCHER}_pin'
    pin.mkdir()
    (pin / '__init__.py').write_text('')
    (pin / 'browser-pin.json').write_text(json.dumps(PIN))


@pytest.fixture
def wrapper(tmp_path):
    build_wrapper(tmp_path)
    env = dict(os.environ)
    env['PYTHONPATH'] = str(tmp_path)
    return tmp_path, env


CHECK = f'''
import importlib, json, sys
import {LAUNCHER}
import camoucore.{LAUNCHER} as impl

modules = json.loads(sys.argv[1])
for name in modules:
    alias = importlib.import_module("{LAUNCHER}." + name)
    real = importlib.import_module("camoucore.{LAUNCHER}." + name)
    assert alias is real, name
    # Importing it under the wrapper's name leaves its spec camoucore's.
    assert real.__spec__.name == "camoucore.{LAUNCHER}." + name, (name, real.__spec__.name)
    assert getattr({LAUNCHER}, name) is real, name

from {LAUNCHER}.sync_api import NewBrowser
from {LAUNCHER} import utils
assert NewBrowser is impl.sync_api.NewBrowser
assert utils is impl.utils
assert {LAUNCHER}.__all__ == impl.__all__
assert all(getattr({LAUNCHER}, name) is getattr(impl, name) for name in impl.__all__)
# One copy of each module: nothing was loaded twice under the wrapper's name.
assert not [m for m in sys.modules if m.startswith("{LAUNCHER}.") and sys.modules[m].__name__ == m]
# A module camoucore does not have is an ImportError that says where to look.
try:
    import {LAUNCHER}.virtdisplay
except ModuleNotFoundError as err:
    assert "imported from camoucore itself" in str(err), err
else:
    raise AssertionError("{LAUNCHER}.virtdisplay imported")

print(impl.browser_pin.pin_file())
print(impl.browser_pin.load_pin().tag)
'''


def test_the_wrapper_is_the_launcher(wrapper):
    root, env = wrapper
    result = subprocess.run(
        [sys.executable, '-c', CHECK, json.dumps(public_modules())],
        env=env, cwd=root, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    pin_file, tag = result.stdout.split()
    # The wrapper's pin wins over the driver's own.
    assert Path(pin_file) == root / f'{LAUNCHER}_pin' / 'browser-pin.json'
    assert tag == PIN['tag']


def test_python_dash_m_runs_the_cli(wrapper):
    root, env = wrapper
    result = subprocess.run(
        [sys.executable, '-m', LAUNCHER, '--help'], env=env, cwd=root, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert 'fetch' in result.stdout


def test_the_console_script_target_is_the_cli():
    # The wrapper's console script is `camouwolf = "camoucore.camouwolf.__main__:cli"`.
    from camoucore.camouwolf.__main__ import cli

    assert cli.name == 'cli' and callable(cli)
