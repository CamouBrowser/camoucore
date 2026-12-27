"""
Helpers to fetch geolocation, timezone, and locale data given an IP
"""

import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, cast

from platformdirs import user_cache_dir
from yaml import dump as yaml_dump
from yaml import load as yaml_load

from ._yaml import Dumper, Loader
from ._warnings import WARNINGS_DATA, _warn_from_caller
from .exceptions import NotInstalledGeoIPExtra, UnknownIPLocation
from .ip import validate_ip
from .locales import SELECTOR, Geolocation
from .download import LOCAL_DATA, unzip, webdl, write_atomic

try:
    import maxminddb  # type: ignore  # noqa: F401 (probes for the geoip extra)
except ImportError:
    ALLOW_GEOIP = False
else:
    ALLOW_GEOIP = True


# One cache for every launcher: the database does not depend on the browser.
GEOIP_DIR = Path(user_cache_dir("camoucore")) / "geoip"
MMDB_DIR = GEOIP_DIR / "mmdb"
GEOIP_CONFIG = GEOIP_DIR / "config.yml"

# A database whose data was built longer ago than this is refreshed. The
# default source publishes weekly, so a week and a day catches every release.
UPDATE_DAYS = 8
# ...but at most once a day, so a source that stops publishing costs one
# download a day rather than one per launch.
RECHECK_DAYS = 1
# How long a refresh waits for its source to answer. The launch it holds up has
# a database already, and may be on a machine with no network.
REFRESH_START_S = 5
# A freshly downloaded build older than this means its source is frozen.
FROZEN_DAYS = 30


def _find_in(data: Dict, key: str) -> Any:
    """
    Resolve a dotted path in a nested dict
    """
    for part in key.split('.'):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
        if data is None:
            return None
    return data


def _load_geoip_repos() -> Tuple[List[Dict], str]:
    """
    Load GeoIP sources and the default source's name from geoip.yml
    """
    with open(LOCAL_DATA / 'geoip.yml', 'r') as f:
        data = yaml_load(f, Loader=Loader)
    return data['geoip'], data['default']


def _get_geoip_config_by_name(name: Optional[str] = None) -> Dict:
    """
    Get GeoIP config by name from geoip.yml. If None, uses default
    """
    repos, default_name = _load_geoip_repos()
    target_name = name or default_name

    def _validate_repo(repo: Dict) -> Dict:
        if 'urls' not in repo:
            raise ValueError(f"GeoIP repo '{repo.get('name')}' missing required urls")
        if 'paths' not in repo:
            raise ValueError(f"GeoIP repo '{repo.get('name')}' missing required paths")
        return repo

    for repo in repos:
        if repo.get('name', '').lower() == target_name.lower():
            return _validate_repo(repo)

    if name:
        available = [r.get('name', 'Unknown') for r in repos]
        raise ValueError(f"GeoIP database '{name}' not found. Available: {available}")

    if repos:
        return _validate_repo(repos[0])
    raise ValueError("No GeoIP repos configured in geoip.yml")


def warn_if_deprecated(config: Dict) -> None:
    """
    Warn that a GeoIP source is deprecated and name the default to use instead
    """
    if config.get('deprecated'):
        _, default_name = _load_geoip_repos()
        _warn_from_caller(
            WARNINGS_DATA['geoip_deprecated'].format(name=config['name'], default=default_name),
            FutureWarning,
        )


def load_geoip_config() -> Dict:
    """
    Load active GeoIP config from disk, falling back to geoip.yml default.

    A saved source the user did not pick explicitly resolves to the default
    when it is deprecated (every cache written before the default changed) or
    no longer in geoip.yml. One picked explicitly and gone raises ValueError.
    """
    if GEOIP_CONFIG.exists():
        with open(GEOIP_CONFIG, 'r') as f:
            saved = yaml_load(f, Loader=Loader) or {}
        name = saved.get('name')
        known = {r.get('name', '').lower() for r in _load_geoip_repos()[0]}
        if not saved.get('explicit') and (name or '').lower() not in known:
            name = None
        config = _get_geoip_config_by_name(name)
        if config.get('deprecated') and not saved.get('explicit'):
            return _get_geoip_config_by_name(None)
        return config
    return _get_geoip_config_by_name(None)


def save_geoip_config(config: Dict, explicit: bool = False) -> None:
    """
    Save active GeoIP source name to disk. `explicit` records that the user
    chose it, so a later default change does not move them off it.
    """
    GEOIP_DIR.mkdir(parents=True, exist_ok=True)
    saved: Dict[str, Any] = {'name': config['name']}
    if explicit:
        saved['explicit'] = True
    with open(GEOIP_CONFIG, 'w') as f:
        yaml_dump(saved, f, Dumper=Dumper, default_flow_style=False)


def get_mmdb_path(ip_version: str = 'ipv4', config: Optional[Dict] = None) -> Path:
    """
    Get path to the mmdb file for the specified IP version
    """
    if config is None:
        config = load_geoip_config()
    name = config.get('name', 'geolite2').lower()
    urls = config.get('urls', {})
    if 'combined' in urls:
        return MMDB_DIR / f"{name}-combined.mmdb"
    return MMDB_DIR / f"{name}-{ip_version}.mmdb"


def geoip_allowed() -> None:
    """
    Checks if the maxminddb module is available
    """
    if not ALLOW_GEOIP:
        raise NotInstalledGeoIPExtra(
            'Please install the geoip extra to use this feature: pip install camoucore[geoip]'
        )


def download_mmdb(
    source: Optional[str] = None,
    progress_callback: Optional[callable] = None,
    activate: bool = True,
    start_timeout: Optional[float] = None,
) -> None:
    """
    Downloads the GeoIP database(s) to geoip/mmdb/. A named `source` becomes
    the user's explicit choice unless `activate` is False. `start_timeout` is
    webdl()'s.
    """
    geoip_allowed()

    config = _get_geoip_config_by_name(source) if source else load_geoip_config()
    urls = config['urls']
    name = config['name'].lower()

    MMDB_DIR.mkdir(parents=True, exist_ok=True)

    extract = config.get('extract', False)
    is_combined = 'combined' in urls

    for ip_ver, url_list in urls.items():
        suffix = '' if is_combined else f' ({ip_ver})'
        dl_desc = f'Downloading {config["name"]}{suffix}'
        ex_desc = f'Extracting {config["name"]}{suffix}'
        max_len = max(len(dl_desc), len(ex_desc))
        dl_desc = dl_desc.ljust(max_len)
        ex_desc = ex_desc.ljust(max_len)

        mmdb_path = MMDB_DIR / f"{name}-{ip_ver}.mmdb"

        if isinstance(url_list, str):
            url_list = [url_list]

        last_error = None
        for url in url_list:
            try:
                with tempfile.NamedTemporaryFile(suffix='.zip' if extract else '.mmdb') as tmp:
                    webdl(
                        url,
                        desc=dl_desc,
                        buffer=tmp,
                        bar=progress_callback is None,
                        progress_callback=progress_callback,
                        start_timeout=start_timeout,
                    )
                    if extract:
                        with tempfile.TemporaryDirectory() as tmpdir:
                            unzip(tmp, tmpdir, desc=ex_desc, bar=progress_callback is None)
                            mmdb_files = list(Path(tmpdir).rglob('*.mmdb'))
                            if not mmdb_files:
                                raise ValueError("No .mmdb file found in archive")
                            write_atomic(mmdb_path, mmdb_files[0].read_bytes())
                    else:
                        # In one step, as above: a copy cut short would leave
                        # half a database where the lookups read it.
                        tmp.seek(0)
                        write_atomic(mmdb_path, tmp.read())
                # The mtime is when we last checked, which needs_update() throttles on
                os.utime(mmdb_path)
                break
            except Exception as e:
                last_error = e
                continue
        else:
            raise last_error or Exception(f"Failed to download {ip_ver}")

        age = _build_age_days(mmdb_path)
        if age is not None and age > FROZEN_DAYS:
            _warn_from_caller(
                WARNINGS_DATA['geoip_frozen'].format(name=config['name'], days=int(age)),
                RuntimeWarning,
            )

    _remove_deprecated_databases(keep=config)
    if activate:
        # A refresh of the active source keeps whether the user chose it
        save_geoip_config(config, explicit=bool(source) or _chosen_explicitly(config))


def _chosen_explicitly(config: Dict) -> bool:
    """
    Whether the saved config names this source as the user's explicit choice
    """
    if not GEOIP_CONFIG.exists():
        return False
    with open(GEOIP_CONFIG, 'r') as f:
        saved = yaml_load(f, Loader=Loader) or {}
    return bool(saved.get('explicit')) and saved.get('name') == config['name']


def _remove_deprecated_databases(keep: Dict) -> None:
    """
    Delete downloaded databases of deprecated sources other than `keep`
    """
    repos, _ = _load_geoip_repos()
    for repo in repos:
        if not repo.get('deprecated') or repo['name'] == keep['name']:
            continue
        for path in MMDB_DIR.glob(f"{repo['name'].lower()}-*.mmdb"):
            path.unlink(missing_ok=True)


def _build_age_days(mmdb_path: Path) -> Optional[float]:
    """
    Days since the database's data was built, from its metadata
    """
    import maxminddb

    try:
        with maxminddb.open_database(str(mmdb_path)) as reader:
            return (time.time() - reader.metadata().build_epoch) / 86400
    except Exception:
        return None


def needs_update(config: Optional[Dict] = None) -> bool:
    """
    Check if the GeoIP database needs an update: its data was built over
    UPDATE_DAYS ago and it was last downloaded over RECHECK_DAYS ago.

    This reads the build date rather than the file's age, so a source that
    keeps serving an old build is noticed.
    """
    if config is None:
        config = load_geoip_config()

    ipv4_path = get_mmdb_path('ipv4', config)
    if not ipv4_path.exists():
        return True

    checked_days = (time.time() - ipv4_path.stat().st_mtime) / 86400
    if checked_days < RECHECK_DAYS:
        return False
    build_days = _build_age_days(ipv4_path)
    return build_days is None or build_days > UPDATE_DAYS


def _mark_checked(config: Dict) -> None:
    """
    Restart the RECHECK_DAYS wait that needs_update() reads from the mtime
    """
    ipv4_path = get_mmdb_path('ipv4', config)
    if ipv4_path.exists():
        os.utime(ipv4_path)


def get_geolocation(ip: str, geoip_db: Optional[str] = None) -> Geolocation:
    """
    Gets the geolocation for an IP address
    """
    import maxminddb

    validate_ip(ip)
    ip_version = 'ipv6' if ':' in ip else 'ipv4'

    # A per-call geoip_db reads its own database without becoming the active one
    config = _get_geoip_config_by_name(geoip_db) if geoip_db else load_geoip_config()
    warn_if_deprecated(config)
    mmdb_path = get_mmdb_path(ip_version, config)

    if not mmdb_path.exists():
        download_mmdb(geoip_db, activate=not geoip_db)
    elif needs_update(config):
        try:
            download_mmdb(geoip_db, activate=not geoip_db, start_timeout=REFRESH_START_S)
        except Exception as e:
            # An outage at the source must not stop a launch that has a database
            _mark_checked(config)
            _warn_from_caller(
                WARNINGS_DATA['geoip_refresh_failed'].format(name=config['name'], error=e),
                RuntimeWarning,
            )
    paths = config['paths']

    with maxminddb.open_database(str(mmdb_path)) as reader:
        resp = cast(Dict[str, Any], reader.get(ip))

        if not resp:
            raise UnknownIPLocation(f"IP not found in database: {ip}")

        iso_code = _find_in(resp, paths['iso_code'])
        longitude = _find_in(resp, paths['longitude'])
        latitude = _find_in(resp, paths['latitude'])
        timezone = _find_in(resp, paths['timezone'])

        iso_code = str(iso_code).upper()
        locale = SELECTOR.from_region(iso_code)

        return Geolocation(
            locale=locale,
            longitude=float(longitude),
            latitude=float(latitude),
            timezone=str(timezone),
        )
