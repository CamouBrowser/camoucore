"""
Manager for handling multiple Camouwolf versions side by side: this launcher's
binding of camoucore.launcher.multiversion.
"""

from pathlib import Path

from camoucore.launcher.multiversion import (  # noqa: F401 -- part of this module's API
    InstalledVersion,
    Multiversion,
    find_install,
    installed_label,
    latest_per_build,
    version_folder_name,
)
from camoucore.launcher.multiversion import _match_install  # noqa: F401

from .pkgman import INSTALL_DIR, PKGMAN  # noqa: F401

MULTIVERSION: Multiversion = PKGMAN.multiversion

BROWSERS_DIR: Path = MULTIVERSION.browsers_dir
CONFIG_FILE: Path = MULTIVERSION.config_file
REPO_CACHE_FILE: Path = MULTIVERSION.repo_cache_file
COMPAT_FLAG: Path = MULTIVERSION.compat_flag

remove_incompatible_data = MULTIVERSION.remove_incompatible_data
load_config = MULTIVERSION.load_config
get_default_channel = MULTIVERSION.get_default_channel
save_config = MULTIVERSION.save_config
load_repo_cache = MULTIVERSION.load_repo_cache
save_repo_cache = MULTIVERSION.save_repo_cache
get_repo_name = MULTIVERSION.get_repo_name
find_installed_by_build = MULTIVERSION.find_installed_by_build
list_installed = MULTIVERSION.list_installed
get_active_path = MULTIVERSION.get_active_path
set_active = MULTIVERSION.set_active
find_installed_version = MULTIVERSION.find_installed_version
install_versioned = MULTIVERSION.install_versioned
remove_version = MULTIVERSION.remove_version
print_tree = MULTIVERSION.print_tree
