"""
CLI package manager for Camouwolf: this launcher's binding of
camoucore.launcher.cli.
"""

from camoucore.launcher import cli as _core
from camoucore.launcher.cli import BrowserUpdate, Cli

from .pkgman import PKGMAN, CamouwolfFetcher
from .utils import DEFAULTS_FILE


class CamouwolfUpdate(BrowserUpdate, CamouwolfFetcher):
    """
    Checks & updates Camouwolf
    """


def _browser():
    from .sync_api import Camouwolf

    return Camouwolf


def _launch_server():
    from .server import launch_server

    launch_server()


def _virtual_gpu():
    from .gpudisplay import VIRTUAL_GPU

    return VIRTUAL_GPU


def _fetch_default_addons():
    from .addons import fetch_default_addons

    fetch_default_addons()


CLI = Cli(
    PKGMAN,
    update=CamouwolfUpdate,
    defaults_file=DEFAULTS_FILE,
    example_version='152.0.7977.42-alpha.1',
    browser=_browser,
    launch_server=_launch_server,
    virtual_gpu=_virtual_gpu,
    fetch_default_addons=_fetch_default_addons,
)


class VersionInfo(_core.VersionInfo):
    def __init__(self) -> None:
        super().__init__(CLI)


cli = CLI.group
(
    sync, fetch, set_cmd, list_cmd, remove, test, server, gpu_xorg_config, gpu_setup,
    version, active_cmd, path_cmd, defaults_cmd,
) = (
    cli.commands[name]
    for name in (
        'sync', 'fetch', 'set', 'list', 'remove', 'test', 'server', 'gpu-xorg-config', 'gpu-setup',
        'version', 'active', 'path', 'defaults',
    )
)
_do_sync = CLI.do_sync
_find_installed = CLI.find_installed
_fail = _core.fail

if __name__ == "__main__":
    cli()
