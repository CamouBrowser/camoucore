"""
A launcher's browser builds: finding them on GitHub, fetching one, and
resolving the one to launch.

Each launcher publishes its builds as release assets of the repositories its
`repos.yml` lists (`<name>-<version>-<build>-<os>.<arch>.zip`). The launcher
binds a `Pkgman` once (`<launcher>.pkgman.PKGMAN`) with its Product, its
CONSTRAINTS (the builds and browser interfaces it supports), its browser pin
and the classes users see under its own names: its RepoConfig and Version
subclasses and its `<Title>Fetcher`. Installs are kept side by side by the
Pkgman's Multiversion (camoucore.launcher.multiversion).
"""

import json
import os
import platform
import re
import sys
import warnings
from dataclasses import dataclass
from functools import total_ordering
from pathlib import Path
from typing import Any, Callable, ClassVar, Dict, List, Optional, Tuple, Type, Union

import requests

from ..download import GITHUB_TOKEN, DownloadBuffer, load_yaml, request, rprint, webdl
from ..exceptions import (
    BrowserNotInstalled,
    MissingRelease,
    ProfileDirectoryError,
    UnsupportedArchitecture,
    UnsupportedOS,
    UnsupportedVersion,
)
from ..host import ARCH_MAP, OS_MAP, OS_NAME
from ..product import Product
from .browser_pin import BrowserPins, matches
from .multiversion import Multiversion

OS_ARCH_MATRIX: Dict[str, List[str]] = {
    'win': ['x86_64', 'i686'],
    'mac': ['x86_64', 'arm64'],
    'lin': ['x86_64', 'arm64', 'i686'],
}


def parse_semver(version: str) -> Tuple[int, ...]:
    """
    Parse a semver string into a comparable tuple
    """
    version = version.lstrip('^~')
    # A prerelease compares as its release: 0.5.8b1 (PEP 440) and 0.5.8-beta.1
    # (semver) are both 0.5.8 -- not 0.5.0, which is what splitting on '.'
    # alone made of them.
    version = re.split(r'(?<=\d)(?:[-+]|(?:a|b|rc|dev|\.dev|\.post)\d*)', version, maxsplit=1)[0]
    parts = []
    for part in version.split('.'):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def library_version() -> str:
    """
    Get the current library version
    """
    from importlib.metadata import version

    try:
        return version('camoucore')
    except Exception:
        return '0.0.0'


def installed_version(name: str) -> Optional[str]:
    """An installed distribution's version, or None."""
    from importlib import metadata

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def wrapper_version(product: Product) -> Optional[str]:
    """
    The version of the package the launcher was installed with: the browser
    repository's wrapper (RELEASING.md, "The wrapper packages"), under the
    launcher's name or an alias. None when camoucore is used on its own.
    """
    return next(filter(None, map(installed_version, product.names)), None)


def find_version_constraints(versions: List[Dict], library_version: str) -> Optional[Dict]:
    """
    Find the browser build constraint for the current library version
    """
    lib_parts = parse_semver(library_version)
    newest: Optional[Dict] = None
    newest_min: Optional[Tuple[int, ...]] = None
    for entry in versions:
        py_lib = entry.get('python_library', {})
        lib_min = parse_semver(py_lib.get('min', '0'))
        lib_max = parse_semver(py_lib.get('max', '999'))
        if lib_min <= lib_parts < lib_max:
            return entry.get('browser')
        if newest_min is None or lib_min > newest_min:
            newest_min, newest = lib_min, entry.get('browser')
    return newest


def channel_bounds(browser: Optional[Dict], channel: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Get the min and max build bounds for a channel
    """
    if not browser:
        return None, None
    if 'stable' in browser or 'prerelease' in browser:
        section = browser.get(channel) or {}
        return section.get('min'), section.get('max')
    return browser.get('min'), browser.get('max')


@total_ordering
@dataclass
class Version:
    """
    A comparable version string (up to 5 parts)

    Whether a build is one the launcher supports is the launcher's question:
    its subclass (`<launcher>.pkgman.Version`) answers it.
    """

    build: str
    version: Optional[str] = None

    def __post_init__(self) -> None:
        self.sorted_rel = tuple(
            [
                *(int(x) if x.isdigit() else ord(x[0]) - 1024 for x in self.build.split('.')),
                *(0 for _ in range(5 - self.build.count('.'))),
            ]
        )

    @property
    def full_string(self) -> str:
        return f"{self.version}-{self.build}"

    @property
    def is_alpha(self) -> bool:
        """
        Whether the build channel is alpha (like 'alpha.26')
        """
        return self.build.split('.')[0].lower() == 'alpha'

    def __eq__(self, other) -> bool:
        return self.sorted_rel == other.sorted_rel

    def __lt__(self, other) -> bool:
        return self.sorted_rel < other.sorted_rel


@dataclass
class RepoConfig:
    """
    Configuration for a browser repository in a launcher's repos.yml
    """

    # The directory holding the launcher's repos.yml: each launcher's subclass sets it.
    data_dir: ClassVar[Path]

    repos: List[str]  # Primary + fallback GitHub repos
    name: str
    pattern: str
    os_map: Dict[str, str]
    arch_map: Dict[str, str]
    stable_min: Optional[str] = None
    stable_max: Optional[str] = None
    prerelease_min: Optional[str] = None
    prerelease_max: Optional[str] = None

    @property
    def repo(self) -> str:
        """
        Primary GitHub repo
        """
        return self.repos[0]

    @classmethod
    def load_repos(cls, spoof_library_version: Optional[str] = None) -> List['RepoConfig']:
        """
        Load repository configurations from repos.yml
        """
        data = load_yaml(cls.data_dir / 'repos.yml')
        return [cls.from_dict(r, spoof_library_version) for r in data.get('browsers', [])]

    @classmethod
    def get_default_name(cls) -> str:
        """
        Get the default repo name from repos.yml
        """
        data = load_yaml(cls.data_dir / 'repos.yml')
        return data.get('default', {}).get('browser', 'Official')

    @classmethod
    def from_dict(cls, d: Dict, spoof_library_version: Optional[str] = None) -> 'RepoConfig':
        """
        Create RepoConfig from dictionary
        """
        if 'pattern' not in d:
            raise ValueError(f"Repo '{d.get('name', 'unknown')}' missing required pattern")

        browser: Optional[Dict] = None
        if d.get('versions'):
            browser = find_version_constraints(d['versions'], spoof_library_version or library_version())
        stable_min, stable_max = channel_bounds(browser, 'stable')
        prerelease_min, prerelease_max = channel_bounds(browser, 'prerelease')

        # Parse comma separated repos list (primary + fallbacks)
        raw_repo = d['repo']
        repos = [r.strip() for r in raw_repo.split(',')] if isinstance(raw_repo, str) else raw_repo

        return cls(
            repos=repos,
            name=d['name'],
            pattern=d['pattern'],
            os_map=OS_MAP,
            arch_map=ARCH_MAP,
            stable_min=stable_min,
            stable_max=stable_max,
            prerelease_min=prerelease_min,
            prerelease_max=prerelease_max,
        )

    @classmethod
    def get_default(cls) -> 'RepoConfig':
        """
        Get the default repository config
        """
        repo = cls.find_by_name(cls.get_default_name())
        if repo:
            return repo
        return cls.load_repos()[0]

    @classmethod
    def find_by_name(cls, name: str) -> Optional['RepoConfig']:
        """
        Find a repo config by name (case-insensitive)
        """
        name_lower = name.lower()
        for repo in cls.load_repos():
            if repo.name.lower() == name_lower:
                return repo
        return None

    def get_os_name(self, spoof_os: Optional[str] = None) -> str:
        """
        Get the mapped OS name
        """
        if spoof_os:
            return spoof_os
        os_name = self.os_map.get(sys.platform)
        if not os_name:
            raise UnsupportedOS(f"OS {sys.platform} is not supported")
        return os_name

    def get_arch(self, spoof_arch: Optional[str] = None) -> str:
        """
        Get the mapped architecture
        """
        if spoof_arch:
            return spoof_arch
        plat_arch = platform.machine().lower()
        arch = self.arch_map.get(plat_arch)
        if not arch:
            raise UnsupportedArchitecture(f"Architecture {plat_arch} is not supported")
        return arch

    def build_pattern(self, spoof_os: Optional[str] = None, spoof_arch: Optional[str] = None) -> re.Pattern:
        """
        Build asset regex from the config pattern string
        """
        replacements = {
            'name': r'(?P<name>\w+)',
            'version': r'(?P<version>[^-]+)',
            'build': r'(?P<build>[^-]+)',
            'os': re.escape(self.get_os_name(spoof_os)),
            'arch': re.escape(self.get_arch(spoof_arch)),
        }
        pattern = self.pattern.replace('.', r'\.')
        regex = re.sub(r'\{(\w+)\}', lambda m: replacements.get(m[1], m[0]), pattern)
        return re.compile(regex)

    def is_version_supported(self, version: Version, is_prerelease: bool = False) -> bool:
        """
        Check if a build is within the supported range for its channel
        """
        if is_prerelease:
            build_min, build_max = self.prerelease_min, self.prerelease_max
        else:
            build_min, build_max = self.stable_min, self.stable_max
        if build_min is None or build_max is None:
            return True
        return Version(build=build_min) <= version <= Version(build=build_max)


@dataclass
class AvailableVersion:
    """
    Information about an available browser build on GitHub
    """

    version: Version
    url: str
    is_prerelease: bool
    # GitHub metadata for tracking changes
    asset_id: Optional[int] = None
    asset_size: Optional[int] = None
    asset_updated_at: Optional[str] = None
    sha256: Optional[str] = None
    asset_created_at: Optional[str] = None
    interface: int = 1

    @property
    def sha8(self) -> str:
        """
        First 8 hex chars of the sha256, or empty when unknown
        """
        return (self.sha256 or "")[:8]

    @property
    def display(self) -> str:
        """
        Display string for the version
        """
        pre = " (prerelease)" if self.is_prerelease else ""
        return f"v{self.version.full_string}{pre}"

    def to_metadata(self) -> Dict[str, Any]:
        """
        Return metadata dict for storing in version.json
        """
        return {
            'version': self.version.version,
            'build': self.version.build,
            'prerelease': self.is_prerelease,
            'asset_id': self.asset_id,
            'asset_size': self.asset_size,
            'asset_updated_at': self.asset_updated_at,
            'sha256': self.sha256,
            'created_at': self.asset_created_at,
            'interface': self.interface,
        }


def installed_interface(path: Path) -> int:
    """The interface recorded in an install's version.json at install time."""
    with open(path / 'version.json', 'rb') as f:
        return int(json.loads(f.read()).get('interface', 1))


def github_api(path: str) -> Any:
    """
    GET a GitHub REST API path, authenticated with GITHUB_TOKEN when it is set
    """
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}"} if GITHUB_TOKEN else {}
    resp = request(f"https://api.github.com/{path}", start_timeout=20, timeout=20, headers=headers)
    resp.raise_for_status()
    return resp.json()


def build_file(executable_path: Union[str, Path], name: str) -> Path:
    """A file the build ships, found from its executable: beside it, or in
    Contents/Resources when the executable is a macOS app bundle's Contents/MacOS/."""
    directory = Path(executable_path).parent
    if directory.name == 'MacOS':
        directory = directory.parent / 'Resources'
    return directory / name


def format_asset_date(iso: Optional[str], now: Optional[Any] = None) -> str:
    """
    Format an asset timestamp as Mon D, or Mon D, YYYY when the year differs
    """
    if not iso:
        return ""
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return ""
    current_year = (now or datetime.now()).year
    month = dt.strftime("%b")
    if dt.year == current_year:
        return f"{month} {dt.day}"
    return f"{month} {dt.day}, {dt.year}"


class Pkgman:
    """One launcher's builds: which it supports, where they are, how to get one."""

    def __init__(
        self,
        product: Product,
        constraints: Any,
        pins: BrowserPins,
        *,
        not_installed: Type[BrowserNotInstalled],
        repo_config: Type[RepoConfig],
        version: Type[Version],
        new_fetcher: Callable[[], 'BrowserFetcher'],
    ) -> None:
        self.product = product
        # The launcher's __version__.CONSTRAINTS: MIN_VERSION, MAX_VERSION,
        # PLAYWRIGHT_BROWSER_FLOORS, INTERFACE, MIN_INTERFACE.
        self.constraints = constraints
        self.pins = pins
        # <Title>NotInstalled, the launcher's own subclass of BrowserNotInstalled.
        self.not_installed = not_installed
        # The launcher's subclasses, so what this returns has the launcher's API.
        self.RepoConfig = repo_config
        self.Version = version
        # Makes the fetcher a missing install is downloaded with.
        self.new_fetcher = new_fetcher

        self.install_dir: Path = product.cache_dir
        self.os_name: str = OS_NAME
        self.launch_files: Dict[str, str] = product.launch_files
        self.version_min = version(build=constraints.MIN_VERSION)
        self.version_max = version(build=constraints.MAX_VERSION)
        # manifest.json interfaces by asset, read once per process.
        self.release_interfaces: Dict[Any, int] = {}
        self.outdated_warned = False
        self.multiversion = Multiversion(self)

    def load_yaml(self, file: str) -> Dict[str, Any]:
        """
        Load one of the launcher's YAML files as a dictionary
        """
        return load_yaml(self.product.package / file)

    def ensure_browser_profile_dir(
        self,
        env: Optional[Dict[str, Union[str, float, bool]]] = None,
        executable: Optional[str] = None,
    ) -> Optional[Path]:
        """Ensure the directory the browser probes on Linux exists before startup.

        The browser probes it (Product.engine.linux_profile_dir) even when
        Playwright supplies a temporary profile. On a read-only HOME, a missing
        directory makes startup stall; an existing directory may itself remain
        read-only. It is named after the build: a build made before a rename,
        whose `executable` has an alias's name, probes the alias's.
        """
        if self.os_name != 'lin':
            return None
        product = self.product
        if executable:
            named = [p for p in self.products if Path(executable).name in (p.name, p.launch_files['lin'])]
            product = named[0] if named else product

        environment = os.environ if env is None else env
        configured_home = environment.get('HOME')
        home = Path(str(configured_home)).expanduser() if configured_home else Path.home()
        profile_dir = home / product.engine.linux_profile_dir.format(name=product.name)
        if profile_dir.is_dir():
            return profile_dir

        title = self.product.title
        try:
            profile_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as error:
            raise ProfileDirectoryError(
                f"{title} requires '{profile_dir}' to exist before launch, but it "
                "could not be created. For a read-only runtime, create this directory "
                "before making HOME read-only."
            ) from error

        if not profile_dir.is_dir():
            raise ProfileDirectoryError(f"{title} requires '{profile_dir}' to be a directory before launch.")
        return profile_dir

    # Versions

    def version_from_path(self, path: Optional[Path] = None) -> Version:
        """
        Get the version from version.json at the given path
        """
        version_path = (path or self.install_dir) / 'version.json'
        if not os.path.exists(version_path):
            raise FileNotFoundError(
                f"Version information not found at {version_path}. "
                f"Please run `{self.product.name} fetch` to install."
            )
        with open(version_path, 'rb') as f:
            version_data = json.loads(f.read())
            if 'release' in version_data:
                version_data['build'] = version_data.pop('release')
            elif 'tag' in version_data:
                version_data['build'] = version_data.pop('tag')
            return self.Version(
                build=version_data['build'],
                version=version_data.get('version'),
            )

    def is_supported(self, version: Version) -> bool:
        return self.effective_version_min() <= version < self.version_max

    def resolved_playwright_version(self) -> Optional[Tuple[int, ...]]:
        """The installed Playwright version, or None if it cannot be determined."""
        from importlib.metadata import version

        try:
            return parse_semver(version('playwright'))
        except Exception:
            return None

    def effective_version_min(self) -> Version:
        """The lowest browser build this install can actually talk to.

        The launcher's minimum, raised by whatever the resolved Playwright
        requires. When the Playwright version cannot be read we fall back to the
        minimum rather than assuming the worst: a spurious forced re-download is
        worse than leaving a working install alone, and pyproject caps
        Playwright anyway.
        """
        floor = self.version_min
        playwright_version = self.resolved_playwright_version()
        if playwright_version is None:
            return floor
        for required_playwright, build in self.constraints.PLAYWRIGHT_BROWSER_FLOORS:
            if playwright_version >= required_playwright and floor < self.Version(build=build):
                floor = self.Version(build=build)
        return floor

    # Browser interfaces

    def interface_supported(self, interface: int) -> bool:
        """Whether this library speaks a browser's declared interface."""
        return self.constraints.MIN_INTERFACE <= interface <= self.constraints.INTERFACE

    def release_interface(self, release: Dict) -> int:
        """
        The browser interface a GitHub release declares in its manifest.json. A
        release without a manifest, or a manifest without the field, predates the
        field and is interface 1.
        """
        manifest = next((a for a in release.get('assets', []) if a.get('name') == 'manifest.json'), None)
        if manifest is None:
            return 1
        key = manifest.get('id') or manifest['browser_download_url']
        if key not in self.release_interfaces:
            resp = request(manifest['browser_download_url'], start_timeout=20, timeout=20)
            resp.raise_for_status()
            self.release_interfaces[key] = int(resp.json().get('interface', 1))
        return self.release_interfaces[key]

    def upgrade_message(self, version: Version, interface: int) -> str:
        """Why a browser needs a newer package, and the command that gets one."""
        name = self.product.name
        return (
            f"{self.product.title} v{version.full_string} needs a newer {name} package: it uses browser interface "
            f"{interface}, and this package supports {self.constraints.MIN_INTERFACE}-"
            f"{self.constraints.INTERFACE}. Upgrade with `pip install -U {name}`."
        )

    def incompatible_message(self, version: Version, interface: int) -> str:
        return (
            f"{self.upgrade_message(version, interface)} "
            f"Or run `{self.product.name} fetch` to install a browser this package supports."
        )

    def warn_if_package_outdated(self) -> None:
        """
        Warn once when the last `<launcher> sync` found a browser release that
        needs a newer package. Reads the sync cache, so a launch makes no request.
        """
        if self.outdated_warned:
            return
        newer = self.multiversion.load_repo_cache().get('incompatible') or []
        if not newer:
            return
        self.outdated_warned = True
        newest = max(newer, key=lambda v: self.Version(build=v['build'], version=v['version']))
        warnings.warn(
            self.upgrade_message(self.Version(build=newest['build'], version=newest['version']), newest['interface']),
            RuntimeWarning,
            stacklevel=3,
        )

    # Releases on GitHub

    def list_available_versions(
        self,
        repo_config: Optional[RepoConfig] = None,
        include_prerelease: bool = True,
        spoof_os: Optional[str] = None,
        spoof_arch: Optional[str] = None,
        include_incompatible: bool = False,
    ) -> List[AvailableVersion]:
        """
        Fetch all supported versions from GitHub for the current platform. With
        include_incompatible, builds that need a newer package are returned too
        (check `interface_supported(v.interface)`) instead of being reported.
        """
        config = repo_config or self.RepoConfig.get_default()
        pattern = config.build_pattern(spoof_os=spoof_os, spoof_arch=spoof_arch)

        os_name = spoof_os or self.os_name
        arch = config.get_arch(spoof_arch)
        if arch not in OS_ARCH_MATRIX.get(os_name, []):
            raise UnsupportedArchitecture(f"Architecture {arch} is not supported for {os_name}")

        releases = []
        last_error = None
        for repo in config.repos:
            try:
                releases = github_api(f"repos/{repo}/releases")
                break
            except Exception as e:
                last_error = e
                continue
        if not releases and last_error:
            raise last_error

        versions = [
            v
            for release in releases
            for v in self.release_versions(release, config, pattern, include_prerelease, include_incompatible)
        ]
        versions.sort(key=lambda x: (x.version, x.asset_created_at or ""), reverse=True)
        return versions

    def tagged_versions(self, repo_config: RepoConfig, tag: str) -> List[AvailableVersion]:
        """
        The supported builds the release tagged `tag` holds for this platform, read
        with one API call per repo of the source. Empty when no repo has the tag.
        """
        for repo in repo_config.repos:
            try:
                release = github_api(f"repos/{repo}/releases/tags/{tag}")
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    continue
                raise
            return self.release_versions(release, repo_config, repo_config.build_pattern())
        return []

    def release_versions(
        self,
        release: Dict,
        config: RepoConfig,
        pattern: re.Pattern,
        include_prerelease: bool = True,
        include_incompatible: bool = False,
    ) -> List[AvailableVersion]:
        """
        The release's assets that match `pattern` and the source's version range
        """
        is_prerelease = release.get('prerelease', False)
        if is_prerelease and not include_prerelease:
            return []

        versions: List[AvailableVersion] = []
        for asset in release['assets']:
            match = pattern.fullmatch(asset['name'])
            if not match:
                continue

            version = self.Version(build=match['build'], version=match['version'])
            asset_prerelease = is_prerelease or version.is_alpha
            if asset_prerelease and not include_prerelease:
                continue
            if not config.is_version_supported(version, asset_prerelease):
                continue
            interface = self.release_interface(release)
            if not self.interface_supported(interface) and not include_incompatible:
                rprint(self.incompatible_message(version, interface), fg="yellow")
                continue

            digest = asset.get('digest') or ''
            sha256 = digest.split(':', 1)[1] if digest.startswith('sha256:') else None

            versions.append(
                AvailableVersion(
                    version=version,
                    url=asset['browser_download_url'],
                    is_prerelease=asset_prerelease,
                    asset_id=asset.get('id'),
                    asset_size=asset.get('size'),
                    asset_updated_at=asset.get('updated_at'),
                    sha256=sha256,
                    asset_created_at=asset.get('created_at'),
                    interface=interface,
                )
            )
        return versions

    # The install to launch

    def not_installed_message(self) -> str:
        """What is missing -- the paired build, a pin, or a channel -- and how to get it."""
        config = self.multiversion.load_config()
        pin = self.pins.effective_pin(config)
        pinned = config.get("pinned")
        channel = config.get("channel") or self.multiversion.get_default_channel()
        name = self.product.name
        if pin:
            missing = f"{pin.repo_name} {pin.spec}, the browser this {name} release pairs with,"
        else:
            missing = f"{channel}/{pinned}" if pinned else channel
        return f"{missing} is not installed. Please run `{name} fetch` to install."

    def installed_verstr(self) -> str:
        """
        Get the full version string of the active install
        """
        active = self.multiversion.get_active_path()
        if active is None:
            raise self.not_installed(self.not_installed_message())
        version = self.version_from_path(active)
        if active.parent.parent.name == "browsers":
            self.pins.warn_if_unpaired(active.parent.name, version.version or "", version.build)
        return version.full_string

    def root_install_supported(self) -> bool:
        """
        Whether the install directory's root holds a supported build.

        Only the pre-multiversion flat layout wrote version.json at the root; the
        versioned layout keeps it under browsers/<repo>/<version>/. A missing root
        version.json means "no legacy install here", so the caller should fall
        through to a fetch rather than raise. The alpha.1 floor masked this: no
        install was ever unsupported, so this branch was never reached.
        """
        try:
            return self.is_supported(self.version_from_path())
        except FileNotFoundError:
            return False

    def browser_path(self, download_if_missing: bool = True) -> Path:
        """
        Full path to the active browser folder (`<launcher>_path`)
        """
        multiversion = self.multiversion
        multiversion.remove_incompatible_data()
        active = multiversion.get_active_path()
        if active:
            installed = self.version_from_path(active)
            interface = installed_interface(active)
            if not self.interface_supported(interface):
                raise UnsupportedVersion(self.incompatible_message(installed, interface))
            if self.is_supported(installed):
                return active

        install_dir = self.install_dir
        if not os.path.exists(install_dir) or not os.listdir(install_dir):
            if not download_if_missing:
                raise self.not_installed(self.not_installed_message())

        elif os.path.exists(install_dir) and self.root_install_supported():
            return install_dir

        else:
            if not download_if_missing:
                # Other builds are installed, but not the one this release pairs with.
                if self.pins.effective_pin():
                    raise self.not_installed(self.not_installed_message())
                raise UnsupportedVersion(f"{self.product.title} executable is outdated.")

        try:
            self.new_fetcher().install()
        except requests.ConnectionError as error:
            raise self.not_installed(
                f"{self.product.title} is not installed, and it could not be downloaded: {error}. "
                f"Run `{self.product.name} fetch` once with internet access, or pass executable_path."
            ) from error

        # Re-check rather than recurse.
        #
        # If the newest published build is still below the floor -- a library
        # published ahead of its browser release, or a repos.yml source that does
        # not carry it -- install() is a no-op ("already installed") and recursing
        # here spun ~1000 fetch attempts into a RecursionError, having hammered the
        # GitHub API into a rate limit on the way. Say what is actually wrong.
        active = multiversion.get_active_path()
        if active and self.is_supported(self.version_from_path(active)):
            return active
        if os.path.exists(install_dir) and self.root_install_supported():
            return install_dir
        raise UnsupportedVersion(
            f"No available {self.product.title} build satisfies this library's minimum "
            f"({self.constraints.MIN_VERSION}). The matching browser release may not be "
            f"published yet; wait for it, or install an older {self.product.name} release."
        )

    @property
    def products(self) -> Tuple[Product, ...]:
        """The launcher, then the launcher under each alias."""
        return (self.product, *self.product.alias_products)

    def build_product(self, root: Path) -> Product:
        """What the build at `root` is named after: the launcher, or, for a
        build made before a rename, the alias whose executable it has."""
        for product in self.products:
            if os.path.exists(self._in_build(root, product.launch_files[self.os_name], product)):
                return product
        return self.product

    def _in_build(self, root: Path, file: str, product: Optional[Product] = None) -> str:
        """`file` in the build at `root`: in the app bundle's Contents/Resources on macOS."""
        if self.os_name == 'mac':
            app = (product or self.build_product(root)).mac_app
            return os.path.abspath(Path(root) / app / 'Contents' / 'Resources' / file)
        return str(Path(root) / file)

    def get_path(self, file: str) -> str:
        """
        Get the path to a file in the active browser directory
        """
        return self._in_build(self.browser_path(), file)

    def launch_path(self, browser_path: Optional[Path] = None) -> str:
        """
        Get the path to the browser executable
        """
        root = browser_path or self.browser_path()
        product = self.build_product(root)
        exec_path = self._in_build(root, product.launch_files[self.os_name], product)

        if not os.path.exists(exec_path):
            raise self.not_installed(
                f"{self.product.title} is not installed at {root}. "
                f"Please run `{self.product.name} fetch` to install."
            )
        return exec_path

    def selected_launch_path(self, specifier: str) -> str:
        """
        The executable of the installed build `specifier` names (the `browser`
        launch option). Like `<launcher> set`, it overrides the pairing: it never
        downloads, and it warns when the build is not the paired one.
        """
        path = self.multiversion.find_installed_version(specifier)
        if path is None:
            raise ValueError(
                f"Browser version '{specifier}' not found. "
                f"Run `{self.product.name} list` to see installed versions."
            )
        version = self.version_from_path(path)
        interface = installed_interface(path)
        if not self.interface_supported(interface):
            raise UnsupportedVersion(self.incompatible_message(version, interface))
        self.pins.warn_if_unpaired(path.parent.name, version.version or "", version.build)
        return self.launch_path(path)


class BrowserFetcher:
    """
    Handles fetching and installing a launcher's browser. Each launcher's
    `<Title>Fetcher` subclass sets `pkgman`.
    """

    pkgman: ClassVar[Pkgman]

    def __init__(
        self,
        repo_config: Optional[RepoConfig] = None,
        selected_version: Optional[AvailableVersion] = None,
    ) -> None:
        self.repo_config = repo_config or self.pkgman.RepoConfig.get_default()
        self.github_repos: List[str] = self.repo_config.repos
        self.github_repo = self.github_repos[0]
        self.is_prerelease: bool = False

        self.arch = self.get_platform_arch()
        self._version_obj: Optional[Version] = None
        self._selected_version: Optional[AvailableVersion] = None
        self.pattern: re.Pattern = self.repo_config.build_pattern()
        self.installed_sha256: Optional[str] = None
        self.installed_created_at: Optional[str] = None
        self.installed_interface: int = 1

        if selected_version:
            self._selected_version = selected_version
            self._version_obj = selected_version.version
            self._url = selected_version.url
            self.is_prerelease = selected_version.is_prerelease
            self.installed_sha256 = selected_version.sha256
            self.installed_created_at = selected_version.asset_created_at
            self.installed_interface = selected_version.interface
        else:
            self.fetch_latest()

    @property
    def installed_sha8(self) -> str:
        """
        First 8 hex chars of the installed asset sha, or empty
        """
        return (self.installed_sha256 or "")[:8]

    def check_asset(self, asset: Dict, release: Optional[Dict] = None) -> Optional[Tuple[Version, str]]:
        """
        Match a release asset against version constraints, OS, and arch
        """
        match = self.pattern.fullmatch(asset['name'])
        if not match:
            return None

        pkgman = self.pkgman
        version = pkgman.Version(build=match['build'], version=match['version'])
        # A released library installs exactly the browser it was released with
        # (browser_pin.py), unless the user explicitly chose something else.
        pin = pkgman.pins.effective_pin()
        if pin and not matches(pin, self.repo_config.name, match['version'], match['build']):
            return None
        is_prerelease = bool(release and release.get('prerelease')) or version.is_alpha
        if not pin and not self.repo_config.is_version_supported(version, is_prerelease):
            return None
        interface = pkgman.release_interface(release) if release else 1
        if not pkgman.interface_supported(interface):
            rprint(pkgman.incompatible_message(version, interface), fg="yellow")
            return None
        self.installed_interface = interface

        digest = asset.get('digest') or ''
        if digest.startswith('sha256:'):
            self.installed_sha256 = digest.split(':', 1)[1]
        self.installed_created_at = asset.get('created_at')

        return version, asset['browser_download_url']

    def missing_asset_error(self) -> None:
        raise MissingRelease(
            f"No matching release found for {self.pkgman.os_name} {self.arch} in the "
            f"supported range. Please update the Python library."
        )

    def _get_releases(self, github_repo: str) -> List[Dict]:
        """
        Fetch releases from a single GitHub repo
        """
        return github_api(f"repos/{github_repo}/releases")

    def get_asset(self) -> Tuple[Version, str]:
        """
        Fetch the first matching release asset, trying fallback repos on failure
        """
        last_error = None
        for repo in self.github_repos:
            try:
                releases = self._get_releases(repo)
                for release in releases:
                    for asset in release['assets']:
                        if data := self.check_asset(asset, release):
                            self.github_repo = repo
                            self.is_prerelease = release.get('prerelease', False)
                            return data
            except Exception as e:
                last_error = e
                continue

        if last_error:
            raise last_error
        self.missing_asset_error()

    def get_platform_arch(self) -> str:
        """
        Get the current platform architecture
        """
        os_name = self.pkgman.os_name
        arch = self.repo_config.get_arch()
        if arch not in OS_ARCH_MATRIX[os_name]:
            raise UnsupportedArchitecture(f"Architecture {arch} is not supported for {os_name}")

        return arch

    def fetch_latest(self) -> None:
        """
        Fetch the latest release for the current platform
        """
        self._version_obj, self._url = self.get_asset()

    @staticmethod
    def download_file(file: DownloadBuffer, url: str) -> DownloadBuffer:
        """
        Download a file from the given URL
        """
        rprint(f'Downloading package: {url}')
        return webdl(url, buffer=file)

    def install(self, replace: bool = False) -> None:
        """
        Download and install the browser to a versioned subdirectory
        """
        self.pkgman.multiversion.install_versioned(self, replace=replace)
        self.pkgman.ensure_browser_profile_dir()

    @property
    def url(self) -> str:
        if self._url is None:
            raise ValueError("Url is not available. Make sure to run fetch_latest first.")
        return self._url

    @property
    def version(self) -> str:
        if self._version_obj is None or not self._version_obj.version:
            raise ValueError("Version is not available. Make sure to run the fetch_latest first.")

        return self._version_obj.version

    @property
    def build(self) -> str:
        if self._version_obj is None:
            raise ValueError("Build information is not available. Make sure to run the installation first.")

        return self._version_obj.build

    @property
    def verstr(self) -> str:
        if self._version_obj is None:
            raise ValueError("Version is not available. Make sure to run the installation first.")
        return self._version_obj.full_string
