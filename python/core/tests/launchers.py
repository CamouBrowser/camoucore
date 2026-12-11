"""
A launcher bound to camoucore.launcher's pkgman and multiversion, as a real
launcher binds them (python/<launcher>/src/pkgman.py), for the tests: one per
engine, everything it reads and writes in a temporary directory.
"""

from types import SimpleNamespace

from camoucore import Product
from camoucore.exceptions import BrowserNotInstalled
from camoucore.launcher import pkgman as core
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
    product = Product(name, name.title(), engine, package=package)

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
    )
