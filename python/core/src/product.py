"""
What a launcher built on camoucore is: its name, and the engine it drives.

Nothing in camoucore names a launcher. A module that needs a launcher's name
(its environment variables, its CLI in a message) takes its Product, so
camoucat and camouwolf can both be imported in one process.
"""

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Dict, Literal, Optional, Tuple

from platformdirs import user_cache_dir, user_config_dir

from ._warnings import register_internal

# The file a launcher writes into its install directory once it holds builds in
# the versioned layout (Multiversion.compat_flag). It tells an install apart
# from a folder of the same name the browser creates for its own cache.
INSTALL_FLAG = '.0.5_FLAG'


@dataclass(frozen=True)
class Engine:
    name: Literal['firefox', 'chromium']
    # Xvfb root geometry for headless="virtual". Firefox reports the claimed
    # screen and window from its patches, so its root can be 1x1. Chromium's
    # window size is the window's own (--window-size), so its root has to hold
    # the largest window an identity can claim.
    virtual_screen: str
    # The executable a build launches, by OS, for a browser named {name}. On
    # Linux Firefox's `{name}` is a shell script that execs `{name}-bin`.
    launch_files: Dict[str, str] = field(hash=False)
    # The directory, relative to HOME, the browser probes on Linux at startup
    # even when given a profile: Firefox's application directory, Chromium's
    # configuration directory.
    linux_profile_dir: str

    @property
    def title(self) -> str:
        """How messages name the engine: 'Firefox'."""
        return self.name.title()


FIREFOX = Engine(
    'firefox',
    virtual_screen='1x1x24',
    launch_files={'win': '{name}.exe', 'mac': '../MacOS/{name}', 'lin': '{name}-bin'},
    linux_profile_dir='.{name}',
)
CHROMIUM = Engine(
    'chromium',
    virtual_screen='3840x2160x24',
    launch_files={'win': '{name}.exe', 'mac': '../MacOS/{name}', 'lin': '{name}'},
    linux_profile_dir='.config/{name}',
)


@dataclass(frozen=True)
class Product:
    # Distribution, CLI, cache and environment-variable name: 'camoucat'.
    name: str
    # How messages name it: 'Camoucat'.
    title: str
    engine: Engine
    # The launcher's package directory. Warnings raised from inside it point at
    # the user's call instead.
    package: Path
    # The names the launcher had before ('camoufox'), still accepted: each is a
    # package of its own (camoucore.<alias>, camoucore/<alias> in npm) that is
    # this launcher under that name, with a browser repository wrapper of its
    # own, and whatever is named after the launcher (an environment variable,
    # the install and config folders, a build's binary and app bundle) is still
    # found under it, the new name first.
    aliases: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        register_internal(self.package)

    @property
    def names(self) -> Tuple[str, ...]:
        """The launcher's name, then its aliases."""
        return (self.name, *self.aliases)

    @property
    def alias_products(self) -> Tuple['Product', ...]:
        """The launcher under each alias: what a build made before the rename
        is named after (its binary, its app bundle)."""
        return tuple(replace(self, name=alias, title=alias.title(), aliases=()) for alias in self.aliases)

    def _user_dir(self, base: Callable[[str], str], marker: Optional[str] = None) -> Path:
        """The launcher's folder under `base`: its own name's, unless that does
        not exist and an alias's does, so an install made before a rename is
        still found and used. With `marker`, a folder holding that file wins
        first: an existing folder without it may not be the launcher's."""
        folders = [Path(base(name)) for name in self.names]
        if marker:
            for folder in folders:
                if (folder / marker).exists():
                    return folder
        for folder in folders:
            if folder.exists():
                return folder
        return folders[0]

    @property
    def cache_dir(self) -> Path:
        """Where the browser is installed (_user_dir). The browser, named after
        the launcher, creates a cache folder under the new name on its first
        run, so the folder holding an install (INSTALL_FLAG) wins over it."""
        return self._user_dir(user_cache_dir, INSTALL_FLAG)

    @property
    def config_dir(self) -> Path:
        """Where the user's defaults file is (_user_dir)."""
        return self._user_dir(user_config_dir)

    @property
    def launch_files(self) -> Dict[str, str]:
        """The executable a build launches, by OS, relative to its install
        (on macOS, to the app bundle's Contents/Resources)."""
        return {os_name: f.format(name=self.name) for os_name, f in self.engine.launch_files.items()}

    @property
    def mac_app(self) -> str:
        """The app bundle a macOS build installs: Camoucat.app."""
        return f'{self.title}.app'

    def env_var(self, key: str) -> str:
        """The environment variable `key` under the launcher's name: CAMOUCAT_<key>."""
        return f'{self.name.upper()}_{key}'

    def getenv(self, key: str) -> Optional[str]:
        """The environment variable `key`, under the launcher's name or, when
        that is not set, an alias's (CAMOUFOX_<key>)."""
        for name in self.names:
            value = os.environ.get(f'{name.upper()}_{key}')
            if value is not None:
                return value
        return None
