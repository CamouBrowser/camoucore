"""The guard against driver code coming back into a browser repository.

Moved here from the browser repositories' ci/tests/test_check_no_driver.py;
each keeps a test that its own checked-in files pass. The fixture browser is
`camoutest` (conftest.py).
"""

import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from camou_browser_ci.check_no_driver import (
    COPIES,
    MAIN,
    WRAPPER_INIT,
    camoucore_ref,
    launcher_modules,
    unaliased_imports,
    violation,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "camou_browser_ci"


@pytest.mark.parametrize("path", [
    "python/src/camoutest/__init__.py",
    "python/pyproject.toml",
    "typescript/src/index.ts",
    "typescript/package.json",
    "pythonlib/camoutest/utils.py",
    "camoutest/fingerprints.py",
    "camoutest/fingerprints/__init__.py",
    "camoutest/data/fonts.json",
    "src/index.ts",
    "launcher.py",
    "docs/example.ts",
    "camoutest_pin/utils.py",
    "npm/launch.js",
    "npm/src/index.ts",
])
def test_driver_code_is_refused(path):
    assert violation(path)


@pytest.mark.parametrize("path", [
    "browser/scripts/gen-fonts-json.py",
    "browser/tests/build-tester/src/lib/checks/extended.ts",
    "ci/release.py",
    ".github/workflows/tests.yml",
    "pyproject.toml",
    "package.json",
    "camoutest_pin/__init__.py",
    "camoutest_pin/browser-pin.json",
    "npm/index.js",
    "npm/index.d.ts",
    "npm/cli.js",
    "npm/package.json",
    "npm/LICENSE",
    "npm/camoutest_pin/browser-pin.json",
    "camoutest/LICENSE",
    "README.md",
    "docs/FONTS.md",
])
def test_the_browser_and_the_wrapper_are_allowed(path):
    assert violation(path) is None


PACKAGES = """
import sys
from pathlib import Path
from camou_browser_ci.config import FIREFOX, Browser, configure
configure(Browser(name="camoutest", title="Camoutest", engine=FIREFOX, repo_root=Path("."), id_salt="x",
                  require_binary=Path, code_roots=("browser", "ci", ".github", "packages/camouold"),
                  pypi_dir="packages/camoutest/pypi", npm_dir="packages/camoutest/npm"))
from camou_browser_ci import check_no_driver, versions
init = check_no_driver.WRAPPER_INIT.read_text(encoding="utf-8")
assert versions.CEILING_FILE == "packages/camoutest/npm/package.json"
for path in sys.argv[1:]:
    print(path if check_no_driver.violation(path, lambda rel: init) else "")
"""


def test_the_wrapper_may_live_under_packages():
    allowed = ["packages/camoutest/pypi/pyproject.toml", "packages/camoutest/pypi/README.md",
               "packages/camoutest/pypi/camoutest/__init__.py", "packages/camoutest/pypi/camoutest_pin/browser-pin.json",
               "packages/camoutest/npm/index.js", "packages/camoutest/npm/camoutest_pin/browser-pin.json",
               "packages/camouold/npm/index.js", "packages/camouold/pypi/camouold/__init__.py"]
    refused = ["packages/camoutest/pypi/camoutest/utils.py", "packages/camoutest/pypi/launcher.py",
               "packages/camoutest/npm/launch.js", "packages/other/index.js", "npm/index.js", "camoutest/__init__.py",
               # Not the CLI and nothing else: the reader gives the __init__.py's text.
               "packages/camoutest/pypi/camoutest/__main__.py"]
    out = subprocess.run([sys.executable, "-c", PACKAGES, *allowed, *refused], cwd=SRC.parent, check=True,
                         capture_output=True, text=True).stdout.splitlines()
    assert [line for line in out if line] == refused


def test_the_wrapper_holds_no_module_of_its_own():
    # The per-module alias stubs the wrapper used to carry are gone: its
    # __init__ aliases every module, so any other file is launcher code.
    stub = 'import importlib\nimport sys\n\nsys.modules[__name__] = importlib.import_module("camoucore.camoutest.utils")\n'
    assert violation("camoutest/utils.py", lambda rel: stub)


def test_the_wrapper_init_and_bootstrap_are_camoucores_copies():
    init = WRAPPER_INIT.read_text()
    bootstrap = (SRC / "bootstrap.py").read_text()
    assert set(COPIES) == {"camoutest/__init__.py", "ci/_bootstrap.py"}
    assert violation("camoutest/__init__.py", lambda rel: init) is None
    assert violation("ci/_bootstrap.py", lambda rel: bootstrap) is None
    # An edited copy drifts from the one every browser repository shares.
    assert violation("camoutest/__init__.py", lambda rel: init + "PATCHED = True\n")
    assert violation("ci/_bootstrap.py", lambda rel: bootstrap.replace("120", "5"))
    assert violation("camoutest/__init__.py")  # unreadable


def test_the_wrapper_main_runs_the_cli_and_nothing_else():
    assert violation("camoutest/__main__.py", lambda rel: MAIN) is None
    assert violation("camoutest/__main__.py", lambda rel: MAIN + "print('hi')\n")


def test_an_import_of_a_module_camoucore_does_not_have_fails():
    files = {
        "browser/tests/a.py": "from camoutest.sync_api import Camoutest\nfrom camoucore.virtdisplay import VirtualDisplay\n",
        "browser/tests/b.py": "import os\n\n    from camoutest.virtdisplay import VirtualDisplay\n",
        "ci/c.py": "import camoutest.fpgen_model\n",
        "browser/tests/d.ts": "import { x } from 'camoutest.virtdisplay'\n",
    }
    found = unaliased_imports(files, {"sync_api", "utils"}, files.get)
    assert [f.split(": ")[0] for f in found] == ["browser/tests/b.py:3", "ci/c.py:1"]
    assert all("import it from camoucore" in f for f in found)


def _tarball(names):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 0
            tar.addfile(info, io.BytesIO(b""))
    return buf.getvalue()


def test_the_launchers_modules_are_read_from_camoucores_sources_at_the_ref():
    seen = []

    def fetch(url):
        seen.append(url)
        return _tarball([
            "camoucore-abc/python/camoutest/src/__init__.py",
            "camoucore-abc/python/camoutest/src/sync_api.py",
            "camoucore-abc/python/camoutest/src/fingerprints/__init__.py",
            "camoucore-abc/python/camoutest/src/data.json",
            "camoucore-abc/python/camoutest/tests/test_x.py",
            "camoucore-abc/python/core/src/virtdisplay.py",
        ])

    assert launcher_modules("v1.2.3", fetch) == {"__init__", "sync_api", "fingerprints"}
    assert seen == ["https://codeload.github.com/CamouBrowser/camoucore/tar.gz/v1.2.3"]


def test_the_ref_is_the_driver_ref_else_the_pinned_release(tmp_path):
    (tmp_path / "pyproject.toml").write_text('dependencies = [\n    "camoucore==0.6.5",\n]\n')
    assert camoucore_ref(tmp_path) == "v0.6.5"
    (tmp_path / "ci").mkdir()
    (tmp_path / "ci" / "driver-ref").write_text("feature-branch\n")
    assert camoucore_ref(tmp_path) == "feature-branch"
