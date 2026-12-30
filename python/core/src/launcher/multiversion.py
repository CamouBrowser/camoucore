"""
A launcher's browser builds, installed side by side.

Each build is installed to `<cache>/browsers/<repo>/<version>-<build>-<sha8>/`;
`config.json` beside them records the active one and the user's channel or
pinned build, and `repo_cache.json` what the last `<launcher> sync` found. A
launcher's Pkgman (camoucore.launcher.pkgman) owns its Multiversion; the
launcher's multiversion module re-exports its members.
"""

import json
import os
import shlex
import shutil
import tempfile
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional

import rich_click as click

from camoucore.compact_json import dumps
from ..download import flatten_single_root, rprint, unzip, verify_sha256
from ..product import INSTALL_FLAG
from .browser_pin import matches

if TYPE_CHECKING:
    from .pkgman import AvailableVersion, BrowserFetcher, Pkgman, Version

# How old an unfinished install is when its process must have been killed.
ABANDONED_S = 24 * 3600


def latest_per_build(versions: List[Dict]) -> List[Dict]:
    """
    Keep one cache dict per version-build, the newest by created_at
    """
    best: Dict[str, Dict] = {}
    for v in versions:
        key = f"{v['version']}-{v['build']}"
        cur = best.get(key)
        if cur is None or (v.get('created_at') or "") > (cur.get('created_at') or ""):
            best[key] = v
    return sorted(
        best.values(),
        key=lambda v: (v['version'], v.get('created_at') or ""),
        reverse=True,
    )


@dataclass
class InstalledVersion:
    """
    Information about an installed browser build
    """

    repo_name: str
    version: 'Version'
    path: Path
    is_active: bool = False
    is_prerelease: bool = False
    asset_id: Optional[int] = None
    asset_size: Optional[int] = None
    asset_updated_at: Optional[str] = None
    sha256: Optional[str] = None
    created_at: Optional[str] = None

    @property
    def relative_path(self) -> str:
        """
        Path relative to the install directory like browsers/jwriter20/150.0.2-beta.25-8020db3b
        """
        return f"browsers/{self.repo_name}/{self.path.name}"

    @property
    def channel_path(self) -> str:
        """
        Channel display string (like official/stable/134.0.2-beta.20)
        """
        ctype = "prerelease" if self.is_prerelease else "stable"
        return f"{self.repo_name}/{ctype}/{self.version.full_string}"

    def get_changes(self, available: 'AvailableVersion') -> List[str]:
        """
        Compare with an available version and return change indicators
        """
        changes: List[str] = []
        if self.is_prerelease and not available.is_prerelease:
            changes.append("prerelease -> stable")
        elif not self.is_prerelease and available.is_prerelease:
            changes.append("stable -> prerelease")

        if self.asset_updated_at and available.asset_updated_at:
            if self.asset_updated_at != available.asset_updated_at:
                changes.append("asset updated")
        elif self.asset_size and available.asset_size:
            if self.asset_size != available.asset_size:
                changes.append("asset updated")

        return changes


def version_folder_name(version: str, build: str, sha8: str = "") -> str:
    """
    Install folder name with an optional sha8 suffix
    """
    base = f"{version}-{build}"
    return f"{base}-{sha8}" if sha8 else base


def _match_install(
    full: str, sha256: Optional[str], by_folder: Dict[str, InstalledVersion], count: int
) -> Optional[InstalledVersion]:
    """
    Get the installed folder for a catalog item
    Falls back to version-build/ (without the sha8) for backwards compatibility
    """
    sha8 = (sha256 or "")[:8]
    if sha8:
        exact = by_folder.get(f"{full}-{sha8}")
        if exact is not None:
            return exact
    legacy = by_folder.get(full)
    if legacy is None:
        return None
    if legacy.sha256:
        return legacy if legacy.sha256 == sha256 else None
    return legacy if count <= 1 else None


def find_install(
    version_build: str, sha256: Optional[str], installed: List[InstalledVersion], count: int = 1
) -> Optional[InstalledVersion]:
    """
    Installed version for a single version-build and sha, legacy folder allowed
    """
    return _match_install(version_build, sha256, {iv.path.name: iv for iv in installed}, count)


def installed_label(iv: InstalledVersion) -> str:
    """
    Short tag to tell coexisting installs apart, date or sha8
    """
    from .pkgman import format_asset_date

    if iv.created_at:
        date = format_asset_date(iv.created_at)
        if date:
            return date
    sha8 = (iv.sha256 or "")[:8]
    return sha8 or ""


class Multiversion:
    """One launcher's installed builds, under its Pkgman's install directory."""

    def __init__(self, pkgman: 'Pkgman') -> None:
        self.pkgman = pkgman
        self.product = pkgman.product

    # Where everything is, under the Pkgman's install directory (a test points
    # the launcher elsewhere by setting pkgman.install_dir alone).

    @property
    def install_dir(self) -> Path:
        return self.pkgman.install_dir

    @property
    def browsers_dir(self) -> Path:
        return self.install_dir / "browsers"

    @property
    def config_file(self) -> Path:
        return self.install_dir / "config.json"

    @property
    def repo_cache_file(self) -> Path:
        return self.install_dir / "repo_cache.json"

    @property
    def compat_flag(self) -> Path:
        """Marks an install directory written in the versioned layout."""
        return self.install_dir / INSTALL_FLAG

    def load_config(self) -> Dict:
        """
        Load user config from disk, or return empty dict
        """
        if self.config_file.exists():
            try:
                return json.loads(self.config_file.read_bytes())
            except ValueError:
                pass
        return {}

    def get_default_channel(self) -> str:
        """
        Get the default repo's stable channel string (like official/stable)
        """
        return f"{self.pkgman.RepoConfig.get_default_name().lower()}/stable"

    def save_config(self, config: Dict) -> None:
        """
        Save user config to disk
        """
        self.install_dir.mkdir(parents=True, exist_ok=True)
        self.config_file.write_bytes(json.dumps(config, indent=2, ensure_ascii=False).encode('utf-8'))

    def load_repo_cache(self) -> Dict:
        """
        Load cached repo data from disk
        """
        if self.repo_cache_file.exists():
            try:
                return json.loads(self.repo_cache_file.read_bytes())
            except ValueError:
                pass
        return {}

    def save_repo_cache(self, cache: Dict) -> None:
        """
        Save repo cache to disk
        """
        self.install_dir.mkdir(parents=True, exist_ok=True)
        self.repo_cache_file.write_bytes(json.dumps(cache, indent=2, ensure_ascii=False).encode('utf-8'))

    def get_repo_name(self, github_repo: str) -> str:
        """
        Get display name for a repo from repos.yml, lowercased
        """
        for repo in self.pkgman.RepoConfig.load_repos():
            if github_repo in repo.repos:
                return repo.name.lower()
        return github_repo.split('/')[0].lower()

    def find_installed_by_build(self, build: str, repo_name: Optional[str] = None) -> Optional[InstalledVersion]:
        """
        Find an installed version by its build string
        """
        for v in self.list_installed():
            if v.version.build == build:
                if repo_name is None or v.repo_name == repo_name:
                    return v
        return None

    def list_installed(self) -> List[InstalledVersion]:
        """
        Scan browsers/ for installed versions, sorted by repo then version descending
        """
        installed: List[InstalledVersion] = []
        config = self.load_config()
        pin = self.pkgman.pins.effective_pin(config)
        active = None if pin else config.get('active_version')

        browsers_dir = self.browsers_dir
        if not browsers_dir.exists():
            return installed

        for repo_dir in browsers_dir.iterdir():
            if not repo_dir.is_dir() or repo_dir.name.startswith('.'):
                continue

            for version_dir in repo_dir.iterdir():
                # A dot folder is an install still being unpacked.
                if not version_dir.is_dir() or version_dir.name.startswith('.'):
                    continue

                version_json = version_dir / 'version.json'
                if not version_json.exists():
                    continue

                try:
                    ver = self.pkgman.version_from_path(version_dir)
                    with open(version_json, 'rb') as f:
                        version_data = json.loads(f.read())
                    rel_path = f"browsers/{repo_dir.name}/{version_dir.name}"
                    installed.append(
                        InstalledVersion(
                            repo_name=repo_dir.name,
                            version=ver,
                            path=version_dir,
                            is_active=(rel_path == active),
                            is_prerelease=version_data.get('prerelease', False),
                            asset_id=version_data.get('asset_id'),
                            asset_size=version_data.get('asset_size'),
                            asset_updated_at=version_data.get('asset_updated_at'),
                            sha256=version_data.get('sha256'),
                            created_at=version_data.get('created_at'),
                        )
                    )
                except (FileNotFoundError, ValueError):
                    continue

        installed.sort(key=lambda x: (x.repo_name, x.version), reverse=True)
        if pin:
            for inst in installed:
                if matches(pin, inst.repo_name, inst.version.version or '', inst.version.build):
                    inst.is_active = True
                    break
        return installed

    def get_active_path(self) -> Optional[Path]:
        """
        Get path to active version, or None if no version is active
        """
        config = self.load_config()

        # A released library launches the build it was released with, whatever
        # active_version names, unless the user explicitly chose otherwise.
        if self.pkgman.pins.effective_pin(config):
            return next((inst.path for inst in self.list_installed() if inst.is_active), None)

        active = config.get('active_version')
        if active:
            path = self.install_dir / active
            if path.exists() and (path / 'version.json').exists():
                return path

        # Only auto-select if user didnt set a channel or pin
        if not config.get('channel') and not config.get('pinned'):
            installed = self.list_installed()
            if installed:
                config['active_version'] = installed[0].relative_path
                self.save_config(config)
                return installed[0].path

        return None

    def set_active(self, relative_path: str) -> None:
        """
        Launch this install, by its relative path, when nothing pins another.

        Under a pin nothing reads active_version here, so it is left alone: an
        older launcher sharing this folder may launch the build it names.
        """
        config = self.load_config()
        if self.pkgman.pins.effective_pin(config):
            return
        config['active_version'] = relative_path
        self.save_config(config)

    def find_installed_version(self, specifier: str) -> Optional[Path]:
        """
        Find an installed version by path, build, full version, or repo/build
        """
        installed = self.list_installed()
        if not installed:
            return None

        specifier_lower = specifier.lower()

        for v in installed:
            if v.relative_path == specifier or v.relative_path == f"browsers/{specifier}":
                return v.path
            if f"browsers/{v.repo_name}/{v.version.full_string}".endswith(specifier):
                return v.path
            if f"{v.repo_name}/{v.version.build}".lower() == specifier_lower:
                return v.path
            if v.version.build.lower() == specifier_lower:
                return v.path
            if v.version.full_string.lower() == specifier_lower:
                return v.path
            if v.version.version and v.version.version.lower() == specifier_lower:
                return v.path

        return None

    def install_versioned(self, fetcher: 'BrowserFetcher', replace: bool = False) -> bool:
        """
        Install to browsers/{repo_name}/{version}-{build}-{sha8}, suffix omitted when no sha

        The build is unpacked into a dot folder beside that one and renamed into
        place, so the folder appears whole, and installs of one build at the same
        time do not touch each other's files: the first to finish stays.
        """
        title = self.product.title
        repo_name = self.get_repo_name(fetcher.github_repo)
        if fetcher._selected_version and fetcher._selected_version.sha256:
            sha8 = fetcher._selected_version.sha8
        else:
            sha8 = getattr(fetcher, "installed_sha8", "")
        version_folder = version_folder_name(fetcher.version, fetcher.build, sha8)
        install_path = self.browsers_dir / repo_name / version_folder
        version_json = install_path / 'version.json'

        if version_json.exists():
            if not replace:
                installed_v = self.find_installed_by_build(fetcher.build, repo_name)
                change_msg = ""
                if installed_v and fetcher._selected_version:
                    changes = installed_v.get_changes(fetcher._selected_version)
                    if changes:
                        change_msg = f" ({', '.join(changes)})"

                rprint(f"Version v{fetcher.verstr} already installed{change_msg}.", fg="yellow")
                if change_msg:
                    rprint("Use --replace to update with the new release.", fg="yellow")
                else:
                    rprint("Use --replace to reinstall.", fg="yellow")
                if not self.load_config().get('active_version'):
                    self.set_active(f"browsers/{repo_name}/{version_folder}")
                return False
            rprint(f"Replacing: {install_path}", fg="yellow")

        # Not mkdtemp(): on Windows its folder is readable by its owner alone,
        # and stays so after the rename.
        partial = install_path.with_name(f".{uuid.uuid4().hex[:8]}")
        replaced = partial.with_name(f"{partial.name}.old")
        try:
            partial.mkdir(parents=True)
            for entry in partial.parent.glob('.*'):
                with suppress(FileNotFoundError):  # its install may finish now
                    if time.time() - entry.stat().st_mtime > ABANDONED_S:
                        shutil.rmtree(entry, ignore_errors=True)

            pinned_sha = self.pkgman.pins.expected_sha256(
                repo_name, fetcher.version, fetcher.build, fetcher.url
            )
            with tempfile.NamedTemporaryFile() as temp_file:
                fetcher.download_file(temp_file, fetcher.url)

                expected_sha = pinned_sha or (
                    fetcher._selected_version.sha256
                    if fetcher._selected_version
                    else getattr(fetcher, "installed_sha256", None)
                )
                verify_sha256(temp_file, expected_sha, desc=f"{title} v{fetcher.verstr}")

                rprint(f'Extracting {title}: {install_path}')
                unzip(temp_file, str(partial))
                # A zip holding one top-level directory installs its contents.
                flatten_single_root(partial)

                if fetcher._selected_version:
                    metadata = fetcher._selected_version.to_metadata()
                else:
                    metadata = {
                        'version': fetcher.version,
                        'build': fetcher.build,
                        'prerelease': fetcher.is_prerelease,
                        'sha256': getattr(fetcher, "installed_sha256", None),
                        'created_at': getattr(fetcher, "installed_created_at", None),
                        'interface': getattr(fetcher, "installed_interface", 1),
                    }
                with open(partial / 'version.json', 'wb') as f:
                    f.write(dumps(metadata).encode('utf-8'))

            if self.pkgman.os_name != 'win':
                os.system(f'chmod -R 755 {shlex.quote(str(partial))}')  # nosec

            if replace:
                with suppress(FileNotFoundError):
                    install_path.rename(replaced)
            try:
                partial.rename(install_path)
            except OSError:
                if not install_path.exists():
                    raise
                # Another install of this build finished first: keep it. Without
                # a version.json it is one an older launcher, which unpacked in
                # place, did not finish.
                if not version_json.exists():
                    install_path.rename(replaced)
                    partial.rename(install_path)

            self.set_active(f"browsers/{repo_name}/{version_folder}")

            # Mark the install dir as compatible with this version
            self.compat_flag.touch()

            rprint(f'\n{title} v{fetcher.verstr} installed.', fg="green")
            rprint(f'Path: {install_path}', fg="green")
            return True

        except Exception as e:
            rprint(f"Error: {e}", fg="red")
            raise
        finally:
            shutil.rmtree(partial, ignore_errors=True)
            # Also after a Ctrl+C. If this fails, the old build stays where it is.
            if replaced.exists() and not install_path.exists():
                replaced.rename(install_path)
            shutil.rmtree(replaced, ignore_errors=True)

    def remove_version(self, path: Path) -> bool:
        """
        Remove a specific version installation
        """
        if not path.exists():
            return False

        rprint(f'Removing: {path}')
        shutil.rmtree(path)

        browsers_dir = self.browsers_dir
        parent = path.parent
        if parent.exists() and parent != browsers_dir and not any(parent.iterdir()):
            parent.rmdir()
        if browsers_dir.exists() and not any(browsers_dir.iterdir()):
            browsers_dir.rmdir()

        config = self.load_config()
        try:
            rel_path = path.relative_to(self.install_dir).as_posix()
            if config.get('active_version') == rel_path:
                remaining = self.list_installed()
                config['active_version'] = remaining[0].relative_path if remaining else None
                self.save_config(config)
        except ValueError:
            pass  # Path not relative to the install directory

        return True

    def print_tree(self, show_header: bool = True, show_paths: bool = False) -> None:
        """
        Print installed versions as a tree
        """
        installed = self.list_installed()

        if not installed:
            rprint("No versions installed.", fg="yellow")
            rprint(f"Run `{self.product.name} fetch` to install.", fg="yellow")
            return

        if show_header:
            rprint("Installed versions:\n", fg="yellow")

        current_repo = None
        for i, v in enumerate(installed):
            is_last = (i == len(installed) - 1) or (installed[i + 1].repo_name != v.repo_name)

            if v.repo_name != current_repo:
                current_repo = v.repo_name
                click.secho(f"{current_repo}/", fg="cyan", bold=True, nl=False)
                if show_paths:
                    click.secho(f" -> {self.browsers_dir / current_repo}", fg="bright_black")
                else:
                    click.echo()

            branch = "└── " if is_last else "├── "
            color = "green" if v.is_active else None

            click.echo(f"    {branch}", nl=False)
            click.secho(f"v{v.version.full_string}", fg=color, bold=v.is_active, nl=False)
            if v.is_prerelease:
                click.secho(" (prerelease)", fg="yellow", nl=False)
            else:
                click.secho(" (stable)", fg="blue", nl=False)
            tag = installed_label(v)
            if tag:
                click.secho(f" ({tag})", fg="bright_black", nl=False)
            if v.is_active:
                click.secho(" (active)", fg="green", bold=True, nl=False)
            click.echo()
