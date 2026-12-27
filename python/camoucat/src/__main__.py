"""
CLI package manager for Camoucat: this launcher's binding of
camoucore.launcher.cli.
"""

from typing import Optional

import click
from camoucore.launcher import cli as _core
from camoucore.launcher.cli import BrowserUpdate, Cli

from .defaults import DEFAULTS_FILE
from .pkgman import PKGMAN, CamoucatFetcher


class CamoucatUpdate(BrowserUpdate, CamoucatFetcher):
    """
    Checks & updates Camoucat
    """


def _browser():
    from .sync_api import Camoucat

    return Camoucat


def _launch_server():
    from .server import launch_server

    launch_server()


def _virtual_gpu():
    from .gpudisplay import VIRTUAL_GPU

    return VIRTUAL_GPU


# The channel `camoucat fetch pro` chooses: Camoucat Pro's published releases.
PRO_CHANNEL = "pro/stable"


def _active_executable(executable_path: Optional[str] = None) -> str:
    """The browser a launch would run: the option, CAMOUCAT_EXECUTABLE_PATH, then the active install."""
    from .pkgman import camoucat_path, launch_path
    from .product import PRODUCT

    return (
        executable_path
        or (PRODUCT.getenv("EXECUTABLE_PATH") or "").strip()
        or launch_path(camoucat_path(download_if_missing=False))
    )


def _active_pro_build():
    """The Pro build a launch would run, or None when it is not a Pro build."""
    from .exceptions import CamoucatNotInstalled, UnsupportedVersion
    from .pkgman import build_file
    from .pro import read_build

    try:
        return read_build(build_file(_active_executable(), "pro-build.json"))
    except (CamoucatNotInstalled, UnsupportedVersion):
        return None
    except ValueError as error:
        _core.fail(str(error))


def _fetch_pro(version: Optional[str]) -> None:
    """
    Install a Camoucat Pro release and make it the chosen build: the newest
    one, which `camoucat fetch` then follows, or `version`, which it keeps.
    """
    import requests

    from . import pro, pro_update
    from .exceptions import CorruptedDownload, ProError, ProNotLaunched
    from .multiversion import load_config, save_config

    try:
        pro.require_key("`camoucat fetch pro`")
        installed = pro_update.fetch(version, _active_pro_build())
    except (ProError, ProNotLaunched, CorruptedDownload, ImportError, requests.RequestException) as error:
        _core.fail(str(error))
    config = load_config()
    config.pop("pinned_sha", None)
    config.pop("pinned", None)
    # In one save: until the channel is chosen, a published launcher's pin decides
    # what launches, and set_active() writes nothing.
    config["channel"] = PRO_CHANNEL
    config["active_version"] = installed.relative_path
    if version:
        config["pinned"] = version
    save_config(config)


def _pro_commands(group: click.Group) -> None:
    """Camoucat Pro's commands: login, logout and pro --activate."""

    @group.command(name="login")
    def login():
        """
        Sign in to Camoucat Pro on this machine (needs a Pro key, or CAMOUCAT_PRO_API)
        """
        from . import pro
        from .exceptions import ProError, ProNotLaunched

        # The key is for the API the installed Pro build leases from.
        build = _active_pro_build()
        if not pro.may_sign_in(build):
            _core.fail(str(ProNotLaunched("Camoucat Pro sign-in is not open yet.")))
        try:
            signed_in = pro.login(echo=click.echo, build=build)
        except ProError as error:
            _core.fail(str(error))
        _core.rprint(
            f"Signed in to {signed_in['account']['name']} as {signed_in['user']['github_login']}. "
            f"The key is stored in {signed_in['path']}.",
            fg="green",
        )

    @group.command(name="logout")
    def logout():
        """
        Delete the Camoucat Pro key stored on this machine
        """
        from .pro import forget_key

        forgotten = forget_key()
        if forgotten is None:
            _core.rprint("No Camoucat Pro key is stored on this machine.", fg="yellow")
            return
        _core.rprint(
            f"Deleted {forgotten} from this machine. It stays valid until you revoke it "
            "in the Camoucat Pro dashboard.",
            fg="green",
        )

    @group.command(name="pro")
    @click.option(
        "--activate",
        is_flag=True,
        help="Mint a lease for the local Pro build, report what it grants, and release it.",
    )
    @click.option(
        "--executable-path",
        type=click.Path(dir_okay=False),
        help="The Pro build's executable. Defaults to CAMOUCAT_EXECUTABLE_PATH, then the active install.",
    )
    @click.option(
        "--os",
        "target_os",
        type=click.Choice(["windows", "macos", "linux"]),
        help="The identity OS to lease for. Defaults to this machine's.",
    )
    @click.pass_context
    def pro_cmd(ctx, activate, executable_path, target_os):
        """
        Check Camoucat Pro on this machine
        """
        if not activate:
            click.echo(ctx.get_help())
            return
        from . import pro
        from .exceptions import CamoucatNotInstalled, ProNotLaunched, UnsupportedVersion
        from .pkgman import build_file

        try:
            pro.require_key("`camoucat pro --activate`")
            executable = _active_executable(executable_path)
        except ProNotLaunched as error:
            _core.fail(str(error))
        except (CamoucatNotInstalled, UnsupportedVersion) as error:
            click.echo(f"[FAIL] no Camoucat Pro build: {error}")
            raise SystemExit(1) from None
        os_code = pro.OS_CODE[target_os or pro.HOST_OS]
        if not pro.activate(str(build_file(executable, "pro-build.json")), os_code, echo=click.echo):
            raise SystemExit(1)


CLI = Cli(
    PKGMAN,
    update=CamoucatUpdate,
    defaults_file=DEFAULTS_FILE,
    example_version='135.0-beta.25',
    browser=_browser,
    launch_server=_launch_server,
    virtual_gpu=_virtual_gpu,
    # The inspector's own cursor is enough.
    test_config={'showcursor': False},
    fetch_named={'pro': _fetch_pro},
    extra_commands=_pro_commands,
)


class VersionInfo(_core.VersionInfo):
    def __init__(self) -> None:
        super().__init__(CLI)


cli = CLI.group
(
    sync, fetch, set_cmd, list_cmd, remove, test, server, gpu_xorg_config, gpu_setup,
    version, active_cmd, path_cmd, defaults_cmd, login, logout, pro_cmd,
) = (
    cli.commands[name]
    for name in (
        'sync', 'fetch', 'set', 'list', 'remove', 'test', 'server', 'gpu-xorg-config', 'gpu-setup',
        'version', 'active', 'path', 'defaults', 'login', 'logout', 'pro',
    )
)
_do_sync = CLI.do_sync
_find_installed = CLI.find_installed
_fail = _core.fail

if __name__ == "__main__":
    cli()
