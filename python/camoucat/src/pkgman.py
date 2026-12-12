"""
Browser package management: this launcher's binding of
camoucore.launcher.pkgman, which finds, fetches and resolves its builds.
"""

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import orjson
import requests  # noqa: F401 -- part of this module's API
from camoucore.download import (  # noqa: F401 -- re-exported for the launcher's modules
    GITHUB_TOKEN,
    DownloadBuffer,
    ProgressCallback,
    console,
    flatten_single_root,
    rprint,
    unzip,
    verify_sha256,
    webdl,
    write_atomic,
)
from camoucore.host import ARCH_MAP, OS_MAP, OS_NAME  # noqa: F401
from camoucore.launcher import pkgman as _core
from camoucore.launcher.pkgman import (  # noqa: F401 -- part of this module's API
    OS_ARCH_MATRIX,
    AvailableVersion,
    BrowserFetcher,
    Pkgman,
    build_file,
    format_asset_date,
    github_api,
    installed_interface,
)
from camoucore.launcher.pkgman import channel_bounds as _channel_bounds  # noqa: F401
from camoucore.launcher.pkgman import find_version_constraints as _find_version_constraints  # noqa: F401
from camoucore.launcher.pkgman import library_version as _get_library_version  # noqa: F401
from camoucore.launcher.pkgman import parse_semver as _parse_semver  # noqa: F401

from .__version__ import CONSTRAINTS
from .browser_pin import PINS
from .exceptions import (  # noqa: F401
    CamoucatNotInstalled,
    MissingRelease,
    ProfileDirectoryError,
    UnsupportedArchitecture,
    UnsupportedOS,
    UnsupportedVersion,
)
from .product import PRODUCT

LOCAL_DATA: Path = PRODUCT.package
# Values both launchers hard-code, kept in one file the TypeScript package also ships.
LAUNCHER_CONSTANTS: Dict[str, Any] = orjson.loads((LOCAL_DATA / 'launcher-constants.json').read_bytes())


class RepoConfig(_core.RepoConfig):
    """
    Configuration for a Camoucat repository (repos.yml)
    """

    data_dir = LOCAL_DATA


class Version(_core.Version):
    """
    A comparable Camoucat build version (up to 5 parts)
    """

    def is_supported(self) -> bool:
        return PKGMAN.is_supported(self)

    @staticmethod
    def from_path(path: Optional[Path] = None) -> _core.Version:
        """
        Get the version from version.json at the given path
        """
        return PKGMAN.version_from_path(path)

    @staticmethod
    def build_minmax() -> Tuple[_core.Version, _core.Version]:
        return PKGMAN.version_min, PKGMAN.version_max


PKGMAN = Pkgman(
    PRODUCT,
    CONSTRAINTS,
    PINS,
    not_installed=CamoucatNotInstalled,
    repo_config=RepoConfig,
    version=Version,
    new_fetcher=lambda: CamoucatFetcher(),
)


class CamoucatFetcher(BrowserFetcher):
    """
    Handles fetching and installing Camoucat
    """

    pkgman = PKGMAN


INSTALL_DIR: Path = PKGMAN.install_dir
LAUNCH_FILE: Dict[str, str] = PKGMAN.launch_files
VERSION_MIN, VERSION_MAX = PKGMAN.version_min, PKGMAN.version_max

load_yaml = PKGMAN.load_yaml
ensure_browser_profile_dir = PKGMAN.ensure_browser_profile_dir
effective_version_min = PKGMAN.effective_version_min
_resolved_playwright_version = PKGMAN.resolved_playwright_version
interface_supported = PKGMAN.interface_supported
release_interface = PKGMAN.release_interface
upgrade_message = PKGMAN.upgrade_message
incompatible_message = PKGMAN.incompatible_message
warn_if_package_outdated = PKGMAN.warn_if_package_outdated
list_available_versions = PKGMAN.list_available_versions
tagged_versions = PKGMAN.tagged_versions
release_versions = PKGMAN.release_versions
_not_installed_message = PKGMAN.not_installed_message
installed_verstr = PKGMAN.installed_verstr
_root_install_supported = PKGMAN.root_install_supported
camoucat_path = PKGMAN.browser_path
# Their names before Camoufox became Camoucat.
camoufox_path = camoucat_path
CamoufoxFetcher = CamoucatFetcher
get_path = PKGMAN.get_path
launch_path = PKGMAN.launch_path
selected_launch_path = PKGMAN.selected_launch_path
