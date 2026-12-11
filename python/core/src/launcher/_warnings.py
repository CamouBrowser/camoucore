"""
A launcher's warning messages, and its FallbackWarning.

The messages both launchers give are worded once, in this package's
warnings.yml, with `{title}` where the launcher's title goes; a launcher's own
are in the warnings.yml beside its modules. LauncherWarnings loads both into
one dict, so a launcher looks every message up the same way.
"""

import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Callable, ClassVar, Dict, Optional

from yaml import load

from .._warnings import _warn_from_caller
from .._yaml import Loader
from ..exceptions import BrowserNotInstalled
from ..product import Product

SHARED_MESSAGES: Path = Path(__file__).parent / 'warnings.yml'


def _load(path: Path) -> Dict[str, str]:
    with open(path, 'r') as f:
        return load(f, Loader=Loader)


class LauncherWarnings:
    """One launcher's messages, and what its warnings report about it."""

    def __init__(self, product: Product, installed_version: Callable[[], str]) -> None:
        self.product = product
        # The launcher's pkgman.installed_verstr.
        self._installed_version = installed_version
        shared = {
            key: message.replace('{title}', product.title) for key, message in _load(SHARED_MESSAGES).items()
        }
        own = _load(product.package / 'warnings.yml')
        overlap = shared.keys() & own.keys()
        if overlap:
            raise KeyError(f'{product.name} words messages camoucore already words: {sorted(overlap)}')
        self.data: Dict[str, str] = {**shared, **own}

    def browser_version(self) -> str:
        try:
            return self._installed_version()
        except BrowserNotInstalled:
            return 'not installed'

    def fallback(self, what: str, instead: str, error: Exception, identity: Optional[str] = None) -> str:
        """The FallbackWarning message: what failed, and a block of versions and
        the error for the user to paste into an issue."""
        try:
            library_version = version('camoucore')
        except PackageNotFoundError:
            library_version = 'source checkout'
        lines = [
            f'{self.product.name}: {library_version}',
            f'browser: {self.browser_version()}',
            f'os: {platform.platform()}',
            f'python: {platform.python_version()}',
            f'error: {type(error).__name__}: {error}',
        ]
        if identity:
            lines.append(f'identity: {identity}')
        report = '\n'.join(f'    {line}' for line in lines)
        return self.data['fallback'].format(what=what, instead=instead, report=report)


class FallbackWarning(RuntimeWarning):
    """
    Raised when part of an identity could not be drawn and a substitute was used.
    Each launcher subclasses it with its `messages`.
    """

    messages: ClassVar[LauncherWarnings]

    @classmethod
    def warn(cls, what: str, instead: str, error: Exception, identity: Optional[str] = None) -> None:
        """
        Warns that `what` failed with `error` and the identity uses `instead`,
        with a block of versions and the error for the user to paste into an issue.
        """
        _warn_from_caller(cls.messages.fallback(what, instead, error, identity), cls)
