"""
What a launcher built on camoucore is: its name, and the engine it drives.

Nothing in camoucore names a launcher. A module that needs a launcher's name
(its environment variables, its CLI in a message) takes its Product, so
camoufox and camouwolf can both be imported in one process.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Literal, Optional, Tuple

from platformdirs import user_cache_dir

from ._warnings import register_internal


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
    # Distribution, CLI, cache and environment-variable name: 'camoufox'.
    name: str
    # How messages name it: 'Camoufox'.
    title: str
    engine: Engine
    # The launcher's package directory. Warnings raised from inside it point at
    # the user's call instead.
    package: Path
    # Other names the launcher is published under, each a package of its own
    # (camoucore.<alias>, camoucore/<alias> in npm) that is this launcher's
    # modules under that name, with a browser repository wrapper of its own.
    aliases: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        register_internal(self.package)

    @property
    def cache_dir(self) -> Path:
        return Path(user_cache_dir(self.name))

    @property
    def launch_files(self) -> Dict[str, str]:
        """The executable a build launches, by OS, relative to its install
        (on macOS, to the app bundle's Contents/Resources)."""
        return {os_name: f.format(name=self.name) for os_name, f in self.engine.launch_files.items()}

    @property
    def mac_app(self) -> str:
        """The app bundle a macOS build installs: Camoufox.app."""
        return f'{self.title}.app'

    def env_var(self, key: str) -> str:
        return f'{self.name.upper()}_{key}'

    def getenv(self, key: str) -> Optional[str]:
        return os.environ.get(self.env_var(key))
