"""
The browser build a copy of a launcher was released with.

Every published camoucore package (PyPI and npm) is stamped at release time
with, for each launcher, the one browser release built from the same sources:
the launcher's `browser-pin.json` names it. By default the launcher fetches and
launches exactly that build, so a library upgrade can never silently run
against a browser whose protocol, prefs, switches or patches it was not tested
with -- and a new browser release can never be picked up by an older library.

A user who explicitly chooses something else (`<launcher> set official/stable`,
`<launcher> set 156.0.1-beta.33`, ...) keeps that choice; launching then warns
that the build differs from the one this library was released with.

The pin that wins is the browser repository's: its `<launcher>` package (PyPI
and npm) depends on exactly one release of this driver and ships
`<launcher>_pin/browser-pin.json`, naming the browser it released with it; a
wrapper published under one of the launcher's aliases ships `<alias>_pin`. Without
that package, the driver reads the launcher's own `browser-pin.json`, which
camoucore's release workflow stamps with the browser its CI tested
(scripts/browser-release.py stamp). A development checkout carries an empty pin
(`{}`): nothing is pinned and the channel logic applies unchanged, because
there is no release to pair with yet. An empty browser-repository pin never
hides a driver pin that names a build (pin_file()).
"""

import json
import warnings
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

from ..exceptions import CorruptedDownload
from ..product import Product


@dataclass(frozen=True)
class BrowserPin:
    tag: str
    repo: str
    repo_name: str
    version: str
    build: str
    # Release file name: its sha256, taken when the package was released.
    sha256: Dict[str, str] = field(default_factory=dict, hash=False)

    @property
    def spec(self) -> str:
        """`<browser version>-<build>`, the form `<launcher> set` and the cache use."""
        return f"{self.version}-{self.build}"


def read_pin(path: Path) -> Optional[BrowserPin]:
    """The pin in `path`, or None for an empty, unreadable or missing one."""
    try:
        data: Dict[str, Any] = json.loads(path.read_bytes())
    except (FileNotFoundError, ValueError):
        return None
    if not data or not data.get("tag"):
        return None
    return BrowserPin(
        tag=data["tag"],
        repo=data["repo"],
        repo_name=data["repo_name"].lower(),
        version=data["version"],
        build=data["build"],
        sha256=data.get("sha256") or {},
    )


def is_explicit_choice(config: Dict[str, Any]) -> bool:
    """Whether the user chose a channel or a build themselves."""
    return bool(config.get("channel") or config.get("pinned"))


def matches(pin: BrowserPin, repo_name: str, version: str, build: str) -> bool:
    return (repo_name.lower(), version, build) == (pin.repo_name, pin.version, pin.build)


def _wrapper_pin(package: str) -> Optional[Path]:
    """The browser-pin.json in the installed `package`, or None without one."""
    from importlib.resources import files

    with suppress(ModuleNotFoundError):
        wrapper = files(package) / "browser-pin.json"
        if wrapper.is_file():
            return Path(str(wrapper))
    return None


class BrowserPins:
    """One launcher's pin: where it is read from, and its once-per-process warning."""

    def __init__(self, product: Product, load_config: Callable[[], Dict[str, Any]]) -> None:
        self.product = product
        # The driver's own pin, read when the browser repository's package is not installed.
        self.own_file: Path = product.package / "browser-pin.json"
        # The browser repository's wrapper ships its pin in one of these
        # packages, `<name>_pin`, for the launcher's name and each alias.
        self.wrapper_packages = tuple(f"{name}_pin" for name in (product.name, *product.aliases))
        # The launcher's channel config (multiversion.load_config).
        self._load_config = load_config
        self.warned = False

    def pin_file(self) -> Path:
        """
        The browser repository's pin when its package is installed and pins a
        build, else the driver's. With wrappers for more than one of the
        launcher's names installed, the first in `wrapper_packages` that
        names a build wins.

        An empty `<launcher>_pin` (`{}`) is a development checkout of the browser
        repository, not a choice to run unpinned: it must not hide a driver pin
        that names a build. `python -m <launcher>` run from that checkout imports
        the checkout's `<launcher>_pin` ahead of the installed one, so the
        browser repository's CI, which stamps the installed driver with the
        release it tests, fetched the stable channel's newest build instead
        (camoucat#1186).
        """
        wrappers = [path for path in map(_wrapper_pin, self.wrapper_packages) if path]
        for path in wrappers:
            if read_pin(path) is not None:
                return path
        if wrappers and read_pin(self.own_file) is None:
            return wrappers[0]
        return self.own_file

    def load_pin(self, path: Optional[Path] = None) -> Optional[BrowserPin]:
        """The stamped pin (pin_file()), or None for an unpinned (development) copy."""
        return read_pin(path or self.pin_file())

    def effective_pin(self, config: Optional[Dict[str, Any]] = None) -> Optional[BrowserPin]:
        """The package pin, unless the user explicitly chose otherwise."""
        pin = self.load_pin()
        if pin is None:
            return None
        if config is None:
            config = self._load_config()
        return None if is_explicit_choice(config) else pin

    def expected_sha256(self, repo_name: str, version: str, build: str, url: str) -> Optional[str]:
        """
        The sha256 the paired build's download at `url` must have, or None for a
        build this package is not paired with.

        GitHub's own digest follows the file, so it cannot tell that a release
        file was replaced. The pin can, and a pin without it is refused.
        """
        pin = self.load_pin()
        if pin is None or not matches(pin, repo_name, version, build):
            return None
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        if not pin.sha256.get(name):
            raise CorruptedDownload(
                f"This {self.product.name} package carries no sha256 for {name}, so the download "
                "cannot be checked. Installation aborted."
            )
        return pin.sha256[name]

    def warn_if_unpaired(self, repo_name: str, version: str, build: str) -> None:
        """Warn once when an explicitly chosen build is not the one this library pairs with."""
        pin = self.load_pin()
        if self.warned or pin is None or matches(pin, repo_name, version, build):
            return
        self.warned = True
        name = self.product.name
        warnings.warn(
            f"Launching {repo_name.lower()} {version}-{build}, which you selected explicitly. "
            f"This {name} release was built and tested with {pin.repo_name} {pin.spec} "
            f"({pin.tag}); other builds may not be compatible. "
            f"Run `{name} set --release` to go back to the paired build.",
            RuntimeWarning,
            stacklevel=3,
        )
