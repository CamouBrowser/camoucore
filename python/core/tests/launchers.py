"""
A launcher bound to camoucore.launcher's pkgman and multiversion, its messages,
its virtual-gpu display and its CLI, as a real launcher binds them
(python/<launcher>/src/pkgman.py, gpudisplay.py, __main__.py), for the tests: one per
engine, everything it reads and writes in a temporary directory.
"""

from types import SimpleNamespace

from camoucore import Product
from camoucore.exceptions import BrowserNotInstalled
from camoucore.launcher import gpudisplay as core_gpudisplay
from camoucore.launcher import pkgman as core
from camoucore.launcher._warnings import LauncherWarnings
from camoucore.launcher.cli import BrowserUpdate, Cli
from camoucore.launcher.browser_pin import BrowserPins

REPOS_YML = """\
default:
  browser: Official

browsers:
  - repo: owner/browser, mirror/browser
    name: Official
    pattern: "{name}-{version}-{build}-{os}.{arch}.zip"
    versions:
      - python_library:
          min: "0.5.0"
          max: "1"
        browser:
          stable:
            min: "beta.19"
            max: "1"
"""

# The releases a test serves for the default repository.
API = "https://api.github.com/repos/owner/browser/releases"


class Constraints:
    MIN_VERSION = 'alpha.1'
    MAX_VERSION = '1'
    PLAYWRIGHT_BROWSER_FLOORS = (((1, 61), 'beta.30'),)
    INTERFACE = 2
    MIN_INTERFACE = 1


class NotInstalled(BrowserNotInstalled):
    pass


def bind(tmp_path, name, engine):
    """The launcher `name` on `engine`: its package in tmp_path/<name>, its cache in tmp_path/cache."""
    package = tmp_path / name
    package.mkdir()
    (package / 'repos.yml').write_text(REPOS_YML)
    (package / 'browser-pin.json').write_text('{}')
    (package / 'warnings.yml').write_text('{}')
    (package / f'{name}.defaults.json').write_text('{"headless": false}\n')
    # A launcher renamed from old<name>: what an install made under that name has is still found.
    product = Product(name, name.title(), engine, package=package, aliases=(f'old{name}',))

    class RepoConfig(core.RepoConfig):
        data_dir = package

    class Version(core.Version):
        def is_supported(self):
            return pkgman.is_supported(self)

    constraints = type('Constraints', (Constraints,), {})
    pins = BrowserPins(product, lambda: pkgman.multiversion.load_config())
    pkgman = core.Pkgman(
        product,
        constraints,
        pins,
        not_installed=NotInstalled,
        repo_config=RepoConfig,
        version=Version,
        new_fetcher=lambda: Fetcher(),
    )

    class Fetcher(core.BrowserFetcher):
        pass

    Fetcher.pkgman = pkgman
    pkgman.install_dir = tmp_path / 'cache'

    messages = LauncherWarnings(product, installed_version=lambda: pkgman.installed_verstr())
    virtual_gpu = core_gpudisplay.VirtualGpu(product, messages.data)

    class GpuDisplay(core_gpudisplay.GpuDisplay):
        pass

    GpuDisplay.virtual_gpu = virtual_gpu

    class Update(BrowserUpdate, Fetcher):
        pass

    def no_hook():
        raise AssertionError('a test reached a hook it did not set')

    cli = Cli(
        pkgman,
        update=Update,
        defaults_file=package / f'{name}.defaults.json',
        example_version='156.0.1-beta.33',
        browser=no_hook,
        launch_server=no_hook,
        virtual_gpu=lambda: virtual_gpu,
    )
    return SimpleNamespace(
        product=product,
        name=name,
        pkgman=pkgman,
        multiversion=pkgman.multiversion,
        pins=pins,
        constraints=constraints,
        RepoConfig=RepoConfig,
        Version=Version,
        Fetcher=Fetcher,
        root=tmp_path / 'cache',
        messages=messages,
        virtual_gpu=virtual_gpu,
        GpuDisplay=GpuDisplay,
        Update=Update,
        cli=cli,
    )
