"""
A launcher's command line: its package manager (sync, fetch, set, list,
remove, active, path, version), `test`, `server`, the virtual-gpu setup
commands and `defaults`.

A launcher binds it once in its __main__.py (`CLI = Cli(PKGMAN, ...)`,
`cli = CLI.group`), with hooks for what is its own: its browser class,
its server, its virtual-gpu binding and, where the browser bundle lacks them,
its default addons. The commands' names, options, help and output read the
launcher's name from its Product.
"""

import shutil
from collections import Counter
from datetime import datetime, timezone
from os import environ
from pathlib import Path
from typing import Any, Callable, Dict, List, NoReturn, Optional, Tuple, Type

import requests
import rich_click as click

from ..download import console, rprint
from ..exceptions import GpuDisplayError
from ..browserforge_model import ensure_browserforge_data
from ..geolocation import (
    ALLOW_GEOIP,
    GEOIP_DIR,
    _load_geoip_repos,
    download_mmdb,
    get_mmdb_path,
    load_geoip_config,
    save_geoip_config,
    warn_if_deprecated,
)
from ..settings import write_user_defaults
from .browser_pin import BrowserPin
from .multiversion import InstalledVersion, find_install, installed_label, latest_per_build
from .pkgman import (
    AvailableVersion,
    BrowserFetcher,
    Pkgman,
    RepoConfig,
    format_asset_date,
    installed_version,
    wrapper_version,
)


def inquirer_select(
    choices: List[Tuple[str, Any]],
    message: str,
) -> Optional[Any]:
    """
    Generic inquirer selection. Returns selected value or None
    """
    import inquirer
    from inquirer.themes import GreenPassion

    try:
        result = inquirer.prompt(
            [inquirer.List("item", message=message, choices=choices, carousel=True)],
            theme=GreenPassion(),
        )
        return result["item"] if result else None
    except KeyboardInterrupt:
        return None


def fail(message: str) -> NoReturn:
    """
    Print an error and exit non-zero, so a script or CI step stops here
    """
    rprint(message, fg="red")
    raise SystemExit(1)


class BrowserUpdate(BrowserFetcher):
    """
    Checks & updates a launcher's browser. The launcher's `<Title>Update`
    subclasses this and its `<Title>Fetcher`.
    """

    def __init__(
        self,
        repo_config: Optional[RepoConfig] = None,
        selected_version: Optional[AvailableVersion] = None,
    ) -> None:
        super().__init__(repo_config=repo_config, selected_version=selected_version)
        try:
            self.current_verstr = self.pkgman.installed_verstr()
        except FileNotFoundError:
            self.current_verstr = None

    def is_updated_needed(self) -> bool:
        return self.current_verstr is None or self.current_verstr != self.verstr

    def update(self, replace: bool = False, i_know_what_im_doing: bool = False) -> None:
        title = self.pkgman.product.title
        if not self.is_updated_needed() and not replace:
            rprint(f"{title} binaries up to date!", fg="green")
            rprint(f"Current version: v{self.current_verstr}", fg="green")
            return

        if self.is_prerelease and not i_know_what_im_doing:
            rprint(f"Warning: v{self.verstr} is a prerelease version!", fg="yellow")
            try:
                confirmed = click.confirm("Continue with prerelease installation?")
            except click.Abort:
                confirmed = False
            if not confirmed:
                fail("Installation cancelled.")

        action = "Installing" if self.current_verstr else "Fetching"
        rprint(f"{action} {title} v{self.verstr}...", fg="yellow")
        self.install(replace=replace)


class Cli:
    """A launcher's click group, bound to its Product, its Pkgman and its hooks."""

    def __init__(
        self,
        pkgman: Pkgman,
        *,
        update: Type[BrowserUpdate],
        example_version: str,
        browser: Callable[[], Any],
        launch_server: Callable[[], Any],
        virtual_gpu: Callable[[], Any],
        test_config: Optional[Dict[str, Any]] = None,
        fetch_default_addons: Optional[Callable[[], Any]] = None,
        defaults_file: Optional[Path] = None,
        fetch_named: Optional[Dict[str, Callable[[Optional[str]], None]]] = None,
        extra_commands: Optional[Callable[[click.Group], None]] = None,
    ) -> None:
        self.pkgman = pkgman
        self.product = pkgman.product
        self.multiversion = pkgman.multiversion
        self.pins = pkgman.pins
        # The launcher's <Title>Update: a BrowserUpdate and its <Title>Fetcher.
        self.update = update
        # The launch defaults `defaults` copies for the user; no command without it.
        self.defaults_file = defaults_file
        # A build `fetch --help` names, of the launcher's own version scheme.
        self.example_version = example_version
        # Hooks into the launcher's own modules, imported when a command runs:
        # its browser class (sync_api.<Title>), launch_server() and VirtualGpu.
        self.browser = browser
        self.launch_server = launch_server
        self.virtual_gpu = virtual_gpu
        # The browser config `test` opens the inspector with.
        self.test_config = test_config
        # Installs the default addons, for a launcher whose browser bundle lacks them.
        self.fetch_default_addons = fetch_default_addons
        # Builds `fetch <name> [version]` installs from somewhere of the
        # launcher's own rather than its repositories: each installs that
        # version, or the newest with None, and makes it the active build.
        # A plain `fetch` follows the one whose channel (`<name>/stable`) the
        # user chose that way.
        self.fetch_named = dict(fetch_named or {})
        # Adds the launcher's own commands to its group.
        self.extra_commands = extra_commands
        self.group = self._build()

    # ----------------------------------------------------------------------
    # helpers
    # ----------------------------------------------------------------------

    def find_installed(self, specifier: str) -> Optional[InstalledVersion]:
        """
        Find installed version by channel path, build, or full version string
        """
        spec = specifier.lower()
        installed = self.multiversion.list_installed()

        parts = spec.split("/")

        for v in installed:
            if any(
                [
                    v.channel_path.lower() == spec,
                    v.relative_path.lower() == spec,
                    v.version.build.lower() == spec,
                    v.version.full_string.lower() == spec,
                ]
            ):
                return v
            # Match repo/version without channel for example official/134.0.2-beta.20
            if len(parts) == 2:
                repo, ver = parts
                if v.repo_name == repo and v.version.full_string.lower() == ver:
                    return v

        # Match repo/channel for example official/stable gets latest installed for that channel
        if len(parts) == 2:
            repo, ctype = parts
            if ctype in ("stable", "prerelease"):
                is_pre = ctype == "prerelease"
                for v in installed:
                    if v.repo_name == repo and v.is_prerelease == is_pre:
                        return v

        return None

    def do_sync(self, spoof_os=None, spoof_arch=None) -> bool:
        """
        Sync available versions from remote repositories. Returns True on success
        """
        rprint("Syncing repositories...", fg="yellow")

        cache = {"repos": [], "incompatible": [], "spoof_os": spoof_os, "spoof_arch": spoof_arch}
        pkgman = self.pkgman

        for repo_config in pkgman.RepoConfig.load_repos():
            rprint(f"  {repo_config.name}...", fg="cyan", nl=False)
            try:
                listed = pkgman.list_available_versions(
                    repo_config=repo_config,
                    include_prerelease=True,
                    spoof_os=spoof_os,
                    spoof_arch=spoof_arch,
                    include_incompatible=True,
                )
                versions = [v for v in listed if pkgman.interface_supported(v.interface)]
                cache["incompatible"] += [
                    {
                        "repo": repo_config.name,
                        "version": v.version.version,
                        "build": v.version.build,
                        "interface": v.interface,
                    }
                    for v in listed
                    if not pkgman.interface_supported(v.interface)
                ]
                repo_data = {
                    "name": repo_config.name,
                    "repo": repo_config.repo,
                    "versions": [
                        {
                            "version": v.version.version,
                            "build": v.version.build,
                            "url": v.url,
                            "is_prerelease": v.is_prerelease,
                            "asset_id": v.asset_id,
                            "asset_size": v.asset_size,
                            "asset_updated_at": v.asset_updated_at,
                            "sha256": v.sha256,
                            "created_at": v.asset_created_at,
                            "interface": v.interface,
                        }
                        for v in versions
                    ],
                }
                cache["repos"].append(repo_data)
                rprint(f" {len(versions)} versions", fg="green")
            except Exception as e:
                rprint(f" Error: {e}", fg="red")

        self.multiversion.save_repo_cache(cache)
        if cache["incompatible"]:
            Version = pkgman.Version
            newest = max(cache["incompatible"], key=lambda v: Version(v["build"], v["version"]))
            rprint(pkgman.upgrade_message(Version(newest["build"], newest["version"]), newest["interface"]), fg="yellow")
        total = sum(len(r["versions"]) for r in cache["repos"])
        platform_str = f" ({spoof_os}/{spoof_arch})" if spoof_os else ""
        rprint(
            f"\nSynced {total} versions from {len(cache['repos'])} repos{platform_str}.",
            fg="green",
        )

        return True

    def ensure_synced(self) -> bool:
        """
        Ensure repo cache exists. Returns True if synced, False if not
        """
        if not self.multiversion.repo_cache_file.exists():
            rprint(f"No repo cache found. Run '{self.product.name} sync' first.", fg="red")
            return False
        return True

    def fetch(self, version: Optional[str], named_version: Optional[str] = None) -> None:
        """
        What `fetch` does: the browser, then the GeoIP database, the BrowserForge
        model and any default addons
        """
        self.multiversion.remove_incompatible_data()
        config = self.multiversion.load_config()
        channel = next((n for n in self.fetch_named if config.get("channel") == f"{n}/stable"), None)
        if version in self.fetch_named:
            self.fetch_named[version](named_version)
        elif named_version:
            raise click.UsageError(
                f"Only `{self.product.name} fetch {' | '.join(self.fetch_named) or '<name>'}` takes a second argument."
            )
        elif not version and channel:
            self.fetch_named[channel](config.get("pinned"))
        else:
            self.fetch_public(config, version)
        if ALLOW_GEOIP:
            download_mmdb()
        ensure_browserforge_data()
        if self.fetch_default_addons:
            # The default addons are not part of this browser's bundle: each is
            # downloaded from the release pinned in the launcher's data, and
            # verified against its sha256.
            try:
                self.fetch_default_addons()
            except Exception as e:
                fail(f"Error installing the default addons: {e}")

    def fetch_public(self, config: dict, version: Optional[str]) -> None:
        pin = None if version else self.pins.effective_pin(config)

        repo_name = spec = tag = None
        if version:
            parts = version.lower().split("/")
            if len(parts) == 1:
                repo_name, spec = self.pkgman.RepoConfig.get_default_name(), parts[0]
            elif len(parts) in (2, 3):
                repo_name, spec = parts[0], parts[-1]
            else:
                fail("Format: version-build, repo/version-build, or repo/channel/version-build")
            spec = spec.lstrip("v")
            tag = f"v{spec}"
        elif pin:
            # This library release pairs with exactly one browser build.
            repo_name, spec, tag = pin.repo_name, pin.spec, pin.tag

        repo_config, selected = (tag and self.tagged_build(repo_name, tag, spec)) or self.synced_build(
            config, repo_name, spec, pin
        )
        try:
            # The paired build is what this release was tested with; installing it
            # needs no "this is a prerelease" confirmation even when it is one.
            self.update(repo_config=repo_config, selected_version=selected).update(
                i_know_what_im_doing=pin is not None
            )
        except Exception as e:
            msg = str(e)
            if "404" in msg or "Not Found" in msg:
                rprint("Release not found (404). Asset may have been removed.", fg="red")
                fail(f"Run '{self.product.name} sync' to refresh available versions.")
            fail(f"Error: {msg}")

    def tagged_build(
        self, repo_name: str, tag: str, spec: str
    ) -> Optional[Tuple[RepoConfig, AvailableVersion]]:
        """
        The build `spec` names, read from its own release with one API call. None
        when the source has no such tag: early builds were published under others.
        """
        repo_config = self.pkgman.RepoConfig.find_by_name(repo_name)
        if repo_config is None:
            return None
        try:
            versions = self.pkgman.tagged_versions(repo_config, tag)
        except requests.RequestException as e:
            fail(f"Error: {e}")
        match = next((v for v in versions if v.version.full_string == spec), None)
        return (repo_config, match) if match else None

    def synced_build(
        self, config: dict, repo_name: Optional[str], spec: Optional[str], pin: Optional[BrowserPin]
    ) -> Tuple[Optional[RepoConfig], AvailableVersion]:
        """
        Sync every source, then resolve against the cache the build fetch was
        asked for: `spec`, the release's pin, or the user's pin or channel
        """
        name = self.product.name
        self.do_sync()
        cache = self.multiversion.load_repo_cache()

        repo_data = None
        ver_data = None
        if pin:
            repo_data = _repo_data(cache, repo_name)
            if repo_data is not None:
                ver_data = _pin_target(repo_data, spec, None)
            if ver_data is None:
                fail(f"{pin.tag}, the browser this {name} release pairs with, is not in "
                     f"{repo_name}'s releases. Run '{name} sync' and try again.")
        elif spec:
            repo_data = _repo_data(cache, repo_name)
            if repo_data is not None:
                ver_data, _ = _resolve_spec(repo_data, spec)
        elif config.get("pinned"):
            channel = config.get("channel", "")
            repo_name = channel.split("/")[0] if "/" in channel else channel
            repo_data = _repo_data(cache, repo_name)
            if repo_data is not None:
                ver_data = _pin_target(repo_data, config["pinned"], config.get("pinned_sha"))
        else:
            channel = config.get("channel") or self.multiversion.get_default_channel()
            repo_name, ctype = (channel.split("/", 1) + ["stable"])[:2]
            repo_data = _repo_data(cache, repo_name)
            if repo_data is not None:
                is_pre = ctype == "prerelease"
                latest = [
                    v
                    for v in latest_per_build(repo_data.get("versions", []))
                    if v.get("is_prerelease", False) == is_pre
                ]
                ver_data = latest[0] if latest else None

        Version = self.pkgman.Version
        if ver_data is None:
            if spec:
                for v in cache.get("incompatible", []):
                    if v["repo"].lower() == (repo_name or "").lower() and \
                            f"{v['version']}-{v['build']}" == spec:
                        fail(self.pkgman.incompatible_message(Version(v["build"], v["version"]), v["interface"]))
            fail(f"Version '{spec or repo_name}' not found in cache. Run '{name} sync'.")

        selected = AvailableVersion(
            version=Version(ver_data["build"], ver_data["version"]),
            url=ver_data["url"],
            is_prerelease=ver_data.get("is_prerelease", False),
            sha256=ver_data.get("sha256"),
            asset_created_at=ver_data.get("created_at"),
            interface=ver_data.get("interface", 1),
        )
        return self.pkgman.RepoConfig.find_by_name(repo_data["name"]), selected

    def set_channel(self, repo_name: str, channel_type: str):
        """
        Set to track a channel (fetches latest on fetch)
        """
        mv = self.multiversion
        config = mv.load_config()
        config["channel"] = f"{repo_name}/{channel_type}"
        config.pop("pinned", None)
        config.pop("pinned_sha", None)

        # Check if latest for this channel is already installed
        is_pre = channel_type == "prerelease"
        cache = mv.load_repo_cache()
        for repo_data in cache.get("repos", []):
            if repo_data["name"].lower() != repo_name.lower():
                continue
            versions = repo_data.get("versions", [])
            candidates = [v for v in versions if v.get("is_prerelease", False) == is_pre]
            if candidates:
                latest_build = candidates[0]["build"]
                for inst in mv.list_installed():
                    if inst.version.build == latest_build and inst.repo_name == repo_name.lower():
                        config["active_version"] = inst.relative_path
                        mv.save_config(config)
                        click.secho(
                            f"Channel: {repo_name.lower()}/{channel_type}", fg="cyan", bold=True
                        )
                        click.secho(f"Using latest: {inst.channel_path} (installed)", fg="green")
                        return
            break

        config.pop("active_version", None)
        mv.save_config(config)
        click.secho(f"Channel: {repo_name.lower()}/{channel_type}", fg="cyan", bold=True)
        click.secho(f"Run '{self.product.name} fetch' to install latest.", fg="yellow")

    def set_pinned(self, repo_name: str, channel_type: str, ver_data: dict, inst, sha: Optional[str] = None):
        """
        Pin a version-build, optionally to a specific dated asset by sha
        """
        mv = self.multiversion
        config = mv.load_config()
        config["channel"] = f"{repo_name.lower()}/{channel_type}"
        config["pinned"] = f"{ver_data['version']}-{ver_data['build']}"
        if sha:
            config["pinned_sha"] = sha
        else:
            config.pop("pinned_sha", None)
        tag = f" ({sha[:8]})" if sha else ""
        display = f"{repo_name.lower()}/{channel_type}/{ver_data['version']}-{ver_data['build']}{tag}"
        if inst:
            config["active_version"] = inst.relative_path
            mv.save_config(config)
            click.secho(f"Pinned: {display} (installed)", fg="green")
        else:
            config.pop("active_version", None)
            mv.save_config(config)
            click.secho(f"Pinned: {display}", fg="cyan", bold=True)
            click.secho(f"Run '{self.product.name} fetch' to install.", fg="yellow")

    def select_geoip_source(self):
        """
        Interactive selection of GeoIP source
        """
        repos, _ = _load_geoip_repos()
        if not repos:
            rprint("No GeoIP sources configured.", fg="red")
            return

        try:
            current = load_geoip_config().get("name", "")
        except ValueError:
            current = ""  # the saved source is gone; picking one replaces it
        choices = [
            (
                r["name"]
                + (" (deprecated)" if r.get("deprecated") else "")
                + (" [active]" if r.get("name") == current else ""),
                r,
            )
            for r in repos
        ]

        selected = inquirer_select(choices, "Select GeoIP source")
        if not selected:
            return

        save_geoip_config(selected, explicit=True)
        rprint(f"GeoIP source: {selected['name']}", fg="green")
        warn_if_deprecated(selected)

    def list_installed(self, show_paths: bool):
        """
        List installed versions
        """
        self.multiversion.print_tree(show_paths=show_paths)

        click.echo()
        click.secho("geoip/", fg="cyan", bold=True, nl=False)
        if show_paths and GEOIP_DIR.exists():
            click.secho(f" -> {GEOIP_DIR}", fg="bright_black")
        else:
            click.echo()

        if GEOIP_DIR.exists():
            try:
                config = load_geoip_config()
            except ValueError as exc:
                # the saved source is gone from the GeoIP list
                rprint(f"    └── {exc}", fg="red")
                return
            mmdb = get_mmdb_path(config=config)
            if mmdb.exists():
                click.echo(f"    └── {mmdb.name} ", nl=False)
                click.secho(f"({config.get('name', 'Default')})", fg="green")
            else:
                rprint("    └── Not downloaded", fg="yellow")
        else:
            rprint("    └── Not configured", fg="yellow")

    def list_all(self, show_paths: bool):
        """
        List all available versions from synced repos
        """
        if not self.ensure_synced():
            return

        cache = self.multiversion.load_repo_cache()
        installed = {v.version.build: v for v in self.multiversion.list_installed()}

        rprint("Available versions:\n", fg="yellow")

        for repo_data in cache.get("repos", []):
            rname = repo_data["name"]
            versions = latest_per_build(repo_data.get("versions", []))

            click.secho(f"{rname}/", fg="cyan", bold=True)

            for i, v in enumerate(versions):
                build = v["build"]
                full_ver = f"{v['version']}-{build}"
                inst = installed.get(build)
                is_last = i == len(versions) - 1

                prefix = "└── " if is_last else "├── "
                color = "green" if inst and inst.is_active else None

                click.echo(f"    {prefix}", nl=False)
                click.secho(f"v{full_ver}", fg=color, bold=inst and inst.is_active, nl=False)

                if v.get("is_prerelease"):
                    click.secho(" (prerelease)", fg="yellow", nl=False)
                else:
                    click.secho(" (stable)", fg="blue", nl=False)

                if inst:
                    if inst.is_active:
                        click.secho(" (installed, active)", fg="green", bold=True, nl=False)
                    else:
                        click.secho(" (installed)", fg="green", nl=False)
                    if show_paths:
                        click.secho(f" -> {inst.path}", fg="bright_black", nl=False)

                click.echo()

            click.echo()

    def version_info(self) -> 'VersionInfo':
        return VersionInfo(self)

    # ----------------------------------------------------------------------
    # commands
    # ----------------------------------------------------------------------

    def _build(self) -> click.Group:  # noqa: C901 -- one closure per command
        cli_self = self
        product = self.product
        name = product.name

        def doc(f):
            """The command's help, worded for this launcher."""
            f.__doc__ = f.__doc__.format(name=name, title=product.title, example=self.example_version)
            return f

        @click.group(name="cli")
        def cli() -> None:
            pass

        @cli.command(name="sync")
        @click.option(
            "--spoof-os",
            type=click.Choice(["auto", "mac", "win", "lin"]),
            help="Spoof OS (auto = native)",
        )
        @click.option(
            "--spoof-arch",
            type=click.Choice(["auto", "x86_64", "i686", "arm64"]),
            help="Spoof architecture (auto = native)",
        )
        def sync(spoof_os, spoof_arch):
            """
            Sync available versions from remote repositories
            """
            if spoof_os == "auto":
                spoof_os = None
            if spoof_arch == "auto":
                spoof_arch = None
            cli_self.do_sync(spoof_os=spoof_os, spoof_arch=spoof_arch)

        @cli.command(name="fetch")
        @click.argument("version", default=None, required=False)
        @click.argument("named_version", default=None, required=False)
        @doc
        def fetch(version, named_version):
            """
            Install the active version, or a specific version

            \b
            Examples:
              {name} fetch                         # install active version
              {name} fetch official/{example}  # install specific version
            """
            cli_self.fetch(version, named_version)

        @cli.command(name="set")
        @click.argument("specifier", required=False)
        @click.option("--geoip", is_flag=True, help="Select GeoIP source instead")
        @click.option(
            "--release", "paired", is_flag=True,
            help=f"Forget any explicit choice and use the browser this {name} release pairs with",
        )
        @doc
        def set_cmd(specifier, geoip, paired):
            """
            \b
            Set the active {title} version to use & fetch.
            By default, this opens an interactive selector for versions and settings.
            You can also pass a specifier to activate directly:
            Pin version:
                {name} set official/stable/134.0.2-beta.20
            Automatically find latest in a channel source:
                {name} set official/stable
            """
            cli_self.set_cmd(specifier, geoip, paired)

        @cli.command(name="list")
        @click.argument("mode", default="installed", type=click.Choice(["installed", "all"]))
        @click.option("--path", "show_paths", is_flag=True, help="Show full paths")
        @doc
        def list_cmd(mode, show_paths):
            """
            List {title} versions

            installed  Show installed versions (default)
            all        Show all available versions from synced repos
            """
            if mode == "all":
                cli_self.list_all(show_paths)
            else:
                cli_self.list_installed(show_paths)

        @cli.command(name="remove")
        @click.argument("version_path", required=False)
        @click.option("--select", is_flag=True, help="Interactively select a version to remove")
        @click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompts")
        def remove(version_path, select, yes):
            """
            \b
            Remove downloaded data. By default, this removes everything.
            Pass --select to pick a browser version to remove.
            """
            cli_self.remove(version_path, select, yes)

        @cli.command(name="test")
        @click.option("--executable-path", help=f"Path to the {product.title} executable", default=None)
        @click.argument("url", default=None, required=False)
        def test(url: Optional[str] = None, executable_path: Optional[str] = None) -> None:
            """
            Open the Playwright inspector
            """
            options: Dict[str, Any] = {"config": cli_self.test_config} if cli_self.test_config else {}
            with cli_self.browser()(
                headless=False,
                env=environ,
                **options,
                executable_path=executable_path,
            ) as browser:
                page = browser.new_page()
                if url:
                    page.goto(url)
                page.pause()

        @cli.command(name="server")
        def server():
            """
            Launch a Playwright server
            """
            cli_self.launch_server()

        @cli.command(name="gpu-xorg-config")
        @click.argument("gpu", required=False)
        def gpu_xorg_config(gpu: Optional[str] = None) -> None:
            """
            Print the Xorg config headless="virtual-gpu" needs for GPU
            """
            virtual_gpu = cli_self.virtual_gpu()
            try:
                click.echo(virtual_gpu.xorg_config(virtual_gpu.select_gpu(gpu)), nl=False)
            except GpuDisplayError as e:
                raise click.ClickException(str(e)) from e

        @cli.command(name="gpu-setup")
        @click.argument("gpu", required=False)
        def gpu_setup(gpu: Optional[str] = None) -> None:
            """
            Print a root script that sets this machine up for headless="virtual-gpu" on GPU
            """
            virtual_gpu = cli_self.virtual_gpu()
            try:
                click.echo(virtual_gpu.setup_script(virtual_gpu.select_gpu(gpu)), nl=False)
            except GpuDisplayError as e:
                raise click.ClickException(str(e)) from e

        @cli.command(name="version")
        def version():
            """
            Display version, package, browser, and storage info
            """
            cli_self.version_info().print_all()

        @cli.command(name="active")
        def active_cmd():
            """
            Print the current active version
            """
            cli_self.active()

        @cli.command(name="path")
        def path_cmd():
            """
            Print the install directory path
            """
            click.echo(cli_self.pkgman.install_dir)

        if self.defaults_file:

            @cli.command(name="defaults")
            def defaults_cmd():
                """
                Write your own copy of the launch defaults, unless you have one, and print its path
                """
                click.echo(write_user_defaults(product, cli_self.defaults_file))

        if self.extra_commands:
            self.extra_commands(cli)
        return cli

    def set_cmd(self, specifier: Optional[str], geoip: bool, paired: bool) -> None:
        """What `set` does."""
        name = self.product.name
        mv = self.multiversion
        if geoip:
            self.select_geoip_source()
            return

        if paired:
            pin = self.pins.load_pin()
            if pin is None:
                rprint(f"This {name} is a development copy; it pairs with no particular browser.", fg="yellow")
                return
            config = mv.load_config()
            for key in ("channel", "pinned", "pinned_sha", "active_version"):
                config.pop(key, None)
            mv.save_config(config)
            click.secho(f"Using the paired browser: {pin.repo_name} {pin.spec} ({pin.tag})", fg="green")
            click.secho(f"Run '{name} fetch' if it is not installed.", fg="yellow")
            return

        if specifier:
            parts = specifier.lower().split("/")

            # 2-part sets a channel like official/stable
            if len(parts) == 2:
                repo_name, ctype = parts
                if ctype not in ("stable", "prerelease"):
                    rprint(f"Unknown channel type '{ctype}'. Use 'stable' or 'prerelease'.", fg="red")
                    return
                self.set_channel(repo_name, ctype)
                return

            # 1-part pins in the default repo, 3-part names the repo and channel
            if len(parts) == 1:
                repo_name, spec = self.pkgman.RepoConfig.get_default_name(), parts[0]
            elif len(parts) == 3:
                repo_name, ctype, spec = parts
                if ctype not in ("stable", "prerelease"):
                    rprint(f"Unknown channel type '{ctype}'. Use 'stable' or 'prerelease'.", fg="red")
                    return
            else:
                rprint(f"Invalid specifier '{specifier}'.", fg="red")
                rprint("Use: version-build, repo/channel, or repo/channel/version-build", fg="yellow")
                return

            if repo_name in self.fetch_named and len(parts) == 3 and ctype == "stable":
                # Its builds come from `fetch <repo_name>`, not a synced repository:
                # only an installed one can be pinned.
                inst = self.find_installed(f"{repo_name}/{spec}")
                if inst is None:
                    fail(f"{self.product.title} {repo_name} {spec} is not installed. Run `{name} fetch {repo_name} {spec}`.")
                self.set_pinned(repo_name, "stable", {"version": inst.version.version, "build": inst.version.build}, inst)
                return

            if not self.ensure_synced():
                return
            repo_data = _repo_data(mv.load_repo_cache(), repo_name)
            if repo_data is None:
                rprint(f"Repo '{repo_name.lower()}' not in cache. Run '{name} sync'.", fg="red")
                return
            ver_data, sha = _resolve_spec(repo_data, spec.lstrip("v"))
            if ver_data is None:
                rprint(f"Version '{spec}' not found in {repo_name.lower()}.", fg="red")
                return
            ctype = "prerelease" if ver_data.get("is_prerelease") else "stable"
            vb = f"{ver_data['version']}-{ver_data['build']}"
            count = sum(1 for x in repo_data.get("versions", []) if f"{x['version']}-{x['build']}" == vb)
            inst = find_install(vb, ver_data.get("sha256"), mv.list_installed(), count)
            self.set_pinned(repo_data["name"], ctype, ver_data, inst, sha=sha)
            return

        if not self.ensure_synced():
            return
        self.interactive_set()

    def interactive_set(self) -> None:
        """`set` with no specifier: pick a channel or a version to pin."""
        import inquirer
        from inquirer.themes import GreenPassion

        mv = self.multiversion
        cache = mv.load_repo_cache()
        installed_list = mv.list_installed()

        if not cache.get("repos"):
            rprint(f"No versions in cache. Run '{self.product.name} sync' first.", fg="red")
            return

        channels = []
        for repo_data in cache["repos"]:
            name = repo_data["name"]
            versions = repo_data.get("versions", [])
            stable = latest_per_build([v for v in versions if not v.get("is_prerelease")])
            prereleases = latest_per_build([v for v in versions if v.get("is_prerelease")])
            if stable:
                channels.append((name, "stable", stable[0]))
            if prereleases:
                channels.append((name, "prerelease", prereleases[0]))

        config = mv.load_config()
        channel = config.get("channel") or mv.get_default_channel()
        pinned = config.get("pinned")
        pinned_sha = config.get("pinned_sha")

        if pinned:
            click.secho(f"Pinned: {channel.lower()}/{pinned}", fg="cyan")
        else:
            click.secho(f"Channel: {channel.lower()}", fg="cyan")
        click.echo()

        # full dated lists so the pin picker can show every date, not just the latest
        channel_versions = {}
        for repo_data in cache["repos"]:
            name = repo_data["name"]
            versions = repo_data.get("versions", [])
            stable = [v for v in versions if not v.get("is_prerelease")]
            prereleases = [v for v in versions if v.get("is_prerelease")]
            if stable:
                channel_versions[(name, "stable")] = stable
            if prereleases:
                channel_versions[(name, "prerelease")] = prereleases

        while True:
            choices = [("Set channel", "channel")]
            for (name, ctype), versions in channel_versions.items():
                label = f"Pin version: {click.style(f'{name.lower()}/{ctype}', fg='cyan', bold=True)}"
                choices.append((label, ("pin", name, ctype, versions)))
            choices.append((click.style("Exit", fg="bright_black"), "exit"))

            answer = inquirer.prompt(
                [inquirer.List("action", message="Select", choices=choices, carousel=True)],
                theme=GreenPassion(),
            )
            if not answer:
                return

            action = answer["action"]

            if action == "exit":
                return

            elif action == "channel":
                ch_choices = []
                for name, ctype, latest in channels:
                    ver_str = f"v{latest['version']}-{latest['build']}"
                    is_current = channel == f"{name}/{ctype}"
                    label = f"{name.lower()}/{ctype} (latest: {ver_str})"
                    if is_current:
                        label = click.style(label, fg="green", bold=True) + " (current)"
                    ch_choices.append((label, (name, ctype, latest)))
                ch_choices.append((click.style("Back", fg="bright_black"), None))

                ch_answer = inquirer.prompt(
                    [
                        inquirer.List(
                            "channel",
                            message="Set channel",
                            choices=ch_choices,
                            carousel=True,
                        )
                    ],
                    theme=GreenPassion(),
                )
                if not ch_answer or ch_answer["channel"] is None:
                    continue

                repo_name, ctype, _ = ch_answer["channel"]
                self.set_channel(repo_name, ctype)
                return

            elif isinstance(action, tuple) and action[0] == "pin":
                _, rname, ctype, versions = action
                vb_counts = Counter(f"{x['version']}-{x['build']}" for x in versions)

                v_choices = []
                for v in versions:
                    vb = f"{v['version']}-{v['build']}"
                    sha = v.get("sha256") or ""
                    date = format_asset_date(v.get("created_at"))
                    inst = find_install(vb, v.get("sha256"), installed_list, vb_counts[vb])
                    is_pinned = pinned == vb and pinned_sha == (sha or None)
                    if is_pinned:
                        color, bold, status = "green", True, "(pinned)"
                    elif inst:
                        color, bold, status = None, False, "(installed)"
                    else:
                        color, bold, status = "bright_black", False, ""
                    cells = [c for c in (date, f"({sha[:8]})" if sha else "", status) if c]
                    meta = ("  " + "  ".join(cells)) if cells else ""
                    v_choices.append((click.style(f"v{vb}", fg=color, bold=bold) + meta, v))

                v_choices.append((click.style("Back", fg="bright_black"), None))

                v_answer = inquirer.prompt(
                    [
                        inquirer.List(
                            "version",
                            message=f"Pin version ({rname.lower()}/{ctype})",
                            choices=v_choices,
                            carousel=True,
                        )
                    ],
                    theme=GreenPassion(),
                )
                if not v_answer or v_answer["version"] is None:
                    continue

                ver_data = v_answer["version"]
                vb = f"{ver_data['version']}-{ver_data['build']}"
                inst = find_install(vb, ver_data.get("sha256"), installed_list, vb_counts[vb])
                self.set_pinned(rname, ctype, ver_data, inst, sha=ver_data.get("sha256"))
                return

    def remove(self, version_path: Optional[str], select: bool, yes: bool) -> None:
        """What `remove` does."""
        mv = self.multiversion
        name = self.product.name

        # Select mode: interactively pick a single version
        if select:
            installed = mv.list_installed()
            if not installed:
                rprint("No browser versions installed.", fg="yellow")
                return

            choices = []
            for v in installed:
                tag = installed_label(v)
                suffix = f" ({tag})" if tag else ""
                choices.append((v.channel_path + suffix + (" [active]" if v.is_active else ""), v))
            target = inquirer_select(choices, "Select version to remove")
            if not target:
                rprint("Cancelled.", fg="yellow")
                return
            if yes or click.confirm(f"Remove {target.channel_path}?"):
                mv.remove_version(target.path)
                rprint(f"Removed {target.channel_path}", fg="green")
            return

        # Specific version: remove just that one
        if version_path:
            target = self.find_installed(version_path)
            if not target:
                rprint(f"Version '{version_path}' not found.", fg="red")
                return
            if yes or click.confirm(f"Remove {target.channel_path}?"):
                mv.remove_version(target.path)
                rprint(f"Removed {target.channel_path}", fg="green")
            return

        # Default: remove everything
        install_dir = self.pkgman.install_dir
        if not install_dir.exists() or not any(install_dir.iterdir()):
            rprint("Nothing to remove.", fg="yellow")
            return

        if yes or click.confirm(f"Remove the {name} data directory ({install_dir})?"):
            shutil.rmtree(install_dir)
            rprint(f"Removed {name} data directory.", fg="green")

    def active(self) -> None:
        """What `active` prints."""
        mv = self.multiversion
        config = mv.load_config()
        pinned = config.get("pinned")
        channel = config.get("channel") or mv.get_default_channel()
        installed = mv.list_installed()

        def _label(v):
            sha8 = (v.sha256 or "")[:8]
            return f"{v.channel_path} ({sha8})" if sha8 else v.channel_path

        pin = self.pins.effective_pin(config)
        if pin:
            target = self.find_installed(f"{pin.repo_name}/{pin.spec}")
            if target:
                click.echo(f"{_label(target)} (paired with this release)")
            else:
                click.echo(f"{pin.repo_name}/{pin.spec} (paired with this release) ", nl=False)
                rprint("(not fetched)", fg="yellow")
            return

        if pinned:
            pinned_sha = config.get("pinned_sha")
            if pinned_sha:
                target = next((v for v in installed if v.sha256 == pinned_sha), None)
            else:
                target = self.find_installed(f"{channel.lower()}/{pinned}")
            if target:
                click.echo(_label(target))
            else:
                click.echo(f"{channel.lower()}/{pinned} ", nl=False)
                rprint("(not fetched)", fg="yellow")
        else:
            for v in installed:
                if v.is_active:
                    click.echo(_label(v))
                    return
            click.echo(f"{channel.lower()} ", nl=False)
            rprint("(not fetched)", fg="yellow")


def _repo_data(cache: dict, repo_name: str) -> Optional[dict]:
    """
    Cache block for a repo by name
    """
    return next((r for r in cache.get("repos", []) if r["name"].lower() == repo_name.lower()), None)


def _resolve_spec(repo_data: dict, spec: str) -> Tuple[Optional[dict], Optional[str]]:
    """
    Resolve a version-build or version-build-sha8 spec against cache entries.
    Returns (asset, sha) for a specific date, (latest, None) to follow the latest,
    or (None, None) when the spec is unknown.
    """
    versions = repo_data.get("versions", [])
    for v in versions:
        sha = v.get("sha256") or ""
        if sha and spec == f"{v['version']}-{v['build']}-{sha[:8]}":
            return v, sha
    for v in latest_per_build(versions):
        if spec == f"{v['version']}-{v['build']}":
            return v, None
    return None, None


def _pin_target(repo_data: dict, pinned: str, pinned_sha: Optional[str]) -> Optional[dict]:
    """
    Cache entry a pin resolves to, the specific sha asset or the latest of the build
    """
    versions = repo_data.get("versions", [])
    if pinned_sha:
        return next((v for v in versions if v.get("sha256") == pinned_sha), None)
    return next(
        (v for v in latest_per_build(versions) if f"{v['version']}-{v['build']}" == pinned), None
    )


class VersionInfo:
    """What `version` prints: packages, the browser, GeoIP and storage."""

    def __init__(self, cli: Cli):
        from rich.table import Table
        from rich.text import Text

        self.cli = cli
        self.Text = Text
        self.console = console
        self.t = Table.grid(padding=(0, 2))

    def _row(self, label, value, style="green"):
        """
        Print a row to the table
        """
        self.t.add_row(self.Text(f"  {label}", style="dim"), self.Text(value, style=style))

    def _header(self, title):
        """
        Print a section title to the table
        """
        self.t.add_row(self.Text(title, style="bold"), self.Text(""))

    def _pkg(self, label, version):
        if version:
            self._row(label, f"v{version}")
        else:
            self._row(label, "?", style="dim")

    def packages(self):
        """
        Add installed package version rows to the table: the package the
        launcher was installed with, then camoucore
        """
        self._header("Python Packages")
        self._pkg(self.cli.product.title, wrapper_version(self.cli.product))
        self._pkg("camoucore", installed_version("camoucore"))
        self._pkg("BrowserForge", installed_version("browserforge"))
        self._pkg("Playwright", installed_version("playwright"))

    def browser(self):
        """
        Add active browser, installed version, and sync status rows to the table
        """
        mv = self.cli.multiversion
        self._header("Browser")

        config = mv.load_config()
        pinned = config.get("pinned")
        channel = config.get("channel") or mv.get_default_channel()

        # Active: what was set (channel or pinned version)
        if pinned:
            self._row("Active", f"{channel.lower()}/{pinned}")
        else:
            self._row("Active", channel.lower())

        # Find the active installed version
        active_v = None
        for v in mv.list_installed():
            if v.is_active:
                active_v = v
                break

        # Browser version
        if active_v:
            self._row("Current browser", f"v{active_v.version.full_string}")
        else:
            self._row("Current browser", "Not installed", style="dim")

        if active_v and active_v.created_at:
            self._row("Build date", format_asset_date(active_v.created_at), style="dim")
        if active_v and active_v.sha256:
            self._row("SHA256", active_v.sha256[:12], style="dim")

        # Is installed?
        if active_v:
            self._row("Installed", "Yes", style="green")
        else:
            self._row("Installed", "No", style="red")

        # Check if installed version is the latest in its own channel
        if active_v:
            ctype = "prerelease" if active_v.is_prerelease else "stable"
            repo_ch = f"{active_v.repo_name}/{ctype}"
            is_latest = False
            cache = mv.load_repo_cache()
            for repo_data in cache.get("repos", []):
                if repo_data["name"].lower() != active_v.repo_name.lower():
                    continue
                candidates = [
                    v
                    for v in repo_data.get("versions", [])
                    if v.get("is_prerelease", False) == active_v.is_prerelease
                ]
                if candidates and active_v.version.build == candidates[0]["build"]:
                    is_latest = True
                break
            self._row(
                f"Latest in {repo_ch}?",
                "Yes" if is_latest else "No",
                style="green" if is_latest else "red",
            )

        # Last repo sync time from cache file mtime
        if mv.repo_cache_file.exists():
            mtime = mv.repo_cache_file.stat().st_mtime
            dt = datetime.fromtimestamp(mtime, tz=timezone.utc).astimezone()
            self._row("Last Sync", dt.strftime("%Y-%m-%d %H:%M"), style="dim")
        else:
            self._row("Last Sync", "Never", style="red")

    def geoip(self):
        """
        Add GeoIP database info rows to the table
        """
        self._header("GeoIP")
        if not ALLOW_GEOIP:
            # maxminddb not installed
            self._row("Status", f"Not supported (install {self.cli.product.name}[geoip])", style="dim")
        else:
            try:
                config = load_geoip_config()
            except ValueError as exc:
                # the saved source is gone from the GeoIP list
                self._row("Database", str(exc), style="red")
                return
            mmdb_path = get_mmdb_path(config=config)
            if mmdb_path.exists():
                # Show active database name and last update time
                self._row("Database", config.get("name", "Unknown"))
                mtime = mmdb_path.stat().st_mtime
                dt = datetime.fromtimestamp(mtime, tz=timezone.utc).astimezone()
                self._row("Updated", dt.strftime("%Y-%m-%d %H:%M"), style="dim")
            else:
                self._row("Database", "Not installed", style="dim")

    def _dir_size(self, path) -> str:
        if not path.exists():
            return "Nothing here"
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        for unit in ("B", "KB", "MB"):
            if total < 1024:
                return f"{total:.1f} {unit}" if unit != "B" else f"{total} B"
            total /= 1024
        return f"{total:.1f} GB"

    def storage(self):
        """
        Get paths and directory sizes
        """
        mv = self.cli.multiversion
        self._header("Storage")
        self._row("Install path", str(self.cli.pkgman.install_dir), style="cyan")
        self._row("Browser(s) directory size", self._dir_size(mv.browsers_dir), style="dim")
        if ALLOW_GEOIP:
            self._row("GeoIP database size", self._dir_size(GEOIP_DIR), style="dim")
        self._row("Config file", str(mv.config_file), style="cyan")
        self._row("Repo cache", str(mv.repo_cache_file), style="cyan")

    def print_all(self):
        self.packages()
        self.browser()
        self.geoip()
        self.storage()
        self.console.print(self.t)

