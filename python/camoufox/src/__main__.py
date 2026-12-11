"""
CLI package manager for Camoufox: this launcher's binding of
camoucore.launcher.cli.
"""

from camoucore.launcher import cli as _core
from camoucore.launcher.cli import BrowserUpdate, Cli

from .defaults import DEFAULTS_FILE
from .pkgman import PKGMAN, CamoufoxFetcher


class CamoufoxUpdate(BrowserUpdate, CamoufoxFetcher):
    """
    Checks & updates Camoufox
    """


def _browser():
    from .sync_api import Camoufox

    return Camoufox


def _launch_server():
    from .server import launch_server

    launch_server()


def _virtual_gpu():
    from .gpudisplay import VIRTUAL_GPU

    return VIRTUAL_GPU


CLI = Cli(
    PKGMAN,
    update=CamoufoxUpdate,
    defaults_file=DEFAULTS_FILE,
    example_version='135.0-beta.25',
    browser=_browser,
    launch_server=_launch_server,
    virtual_gpu=_virtual_gpu,
    # The inspector's own cursor is enough.
    test_config={'showcursor': False},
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
