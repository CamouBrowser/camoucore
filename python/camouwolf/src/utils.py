import base64
import hashlib
import ipaddress
import json
import math
import os
import platform
import re
import secrets
import subprocess  # nosec
from functools import partial, wraps
from importlib.metadata import version as package_version
from os import environ
from os.path import abspath
from pathlib import Path
from pprint import pprint
from typing import AbstractSet, Any, Callable, Dict, List, Literal, NamedTuple, Optional, Tuple, Union


from camoucore.compact_json import dumps
from . import clienthints, coherence, driver_defaults, pro
from ._warnings import WARNINGS_DATA, LeakWarning, _warn_from_caller
from .addons import DefaultAddons, add_default_addons, confirm_paths
from camoucore.display import has_display, largest_display
from .exceptions import (
    IncoherentIdentity,
    UnknownIPLocation,
    InvalidOS,
    InvalidPropertyType,
    NonChromeFingerprint,
    ProNotAvailable,
    UnknownProperty,
    UnsupportedOSSpoof,
)
from .fingerprints import (
    DEFAULT_MEDIA_DEVICES,
    ESSENTIAL_FONTS,
    OS_KEYS,
    OS_NAMES,
    Screen,
    clamp_screen_to_display,
    clamp_window_dimensions,
    clamp_window_position,
    draw_device_memory,
    fingerprint_os,
    fit_mac_screen,
    fix_hardware_concurrency,
    fix_screen_no_taskbar,
    from_fpgen,
    generate_fingerprint,
    handle_window_size,
    raise_screen_to_modern_floor,
    reported_cores,
    snap_window_to_device_pixels,
    window_switch_bounds,
)
from camoucore.geolocation import geoip_allowed, get_geolocation
from .gpudisplay import GPU_SWITCHES, GpuDisplay, select_gpu
from .host_rendering import host_gpu, renders_on_hardware
from .humanize import HumanizeSetting
from .humanize import normalize as normalize_humanize
from camoucore.ip import Proxy, public_ip, public_ipv6, valid_ipv4
from camoucore.locales import handle_locales
from camoucore.passthrough import IDENTITY_OPTIONS, check_passthrough, warn_passthrough
from camoucore.settings import apply_defaults, load_defaults
from camoucore.telemetry import Telemetry, telemetry_enabled
from camoucore.launcher.identity_os import is_pro_build, pro_renders, refuse_other_os, standard_identity_os
from camoucore.launcher.utils import (  # noqa: F401 -- part of this module's API
    STOCK_MEDIA_DEFAULTS,
    ListOrString,
    async_attach_vd,
    driver_pid,
    is_domain_set,
    merge_into,
    sync_attach_vd,
    validate_timezone,
)
from camoucore.launcher.utils import wrap_context_factories as _wrap_context_factories

from .multiversion import get_active_path
from .product import PRODUCT
from .pkgman import (
    INSTALL_DIR,
    LOCAL_DATA,
    OS_NAME,
    build_file,
    ensure_browser_profile_dir,
    installed_verstr,
    launch_path,
    selected_launch_path,
    warn_if_package_outdated,
)
from .switches import (
    IGNORED_DEFAULT_ARGS,
    SOFTWARE_WEBGL_SWITCH,
    HEADLESS_GPU_SWITCH,
    PLAYWRIGHT_HEADLESS_ARGS,
    LAUNCHER_DISABLED_FEATURES,
    audit_switches,
    merge_list_switches,
)
from camoucore.virtdisplay import VirtualDisplay
from .webgl import chrome_gpus, readout_names, usable_gpu


# The schema of the config the browser reads: every key, with its type.
PROPERTIES_FILE: Path = LOCAL_DATA / 'data' / 'properties.json'
SYSTEM_COLORS: Dict[str, Dict[str, int]] = json.loads((LOCAL_DATA / 'data' / 'system-colors.json').read_bytes())
CHROME_LANGUAGES: Dict[str, Any] = json.loads((LOCAL_DATA / 'data' / 'chrome-languages.json').read_bytes())
# The documented launch defaults; the repository root holds the same file.
DEFAULTS_FILE: Path = LOCAL_DATA / 'camouwolf.defaults.json'

# How many fingerprints to draw before giving up on one whose GPU the identity
# can claim. fpgen's GPU condition already excludes software renderers, so a
# redraw only happens for a record whose ANGLE backend its own OS never uses.
MAX_FINGERPRINT_DRAWS = 20

FONT_FILE_SUFFIXES = ('.ttf', '.otf', '.ttc', '.woff', '.woff2', '.pfb')


"""
Environment: the identity travels in CAMOU_CONFIG_<n>, never in argv.
"""


def _font_scan_dirs(fonts_dir: str, os_dir: str) -> List[str]:
    """The bundled font directories an identity on `os_dir` may see.

    fontconfig scans a <dir> recursively, so the parent is never named when the
    bundle is split by OS: it would make every other OS's files candidates for
    glyph fallback.
    """
    groups_path = os.path.join(fonts_dir, 'groups.json')
    os_key = OS_KEYS.get(os_dir)
    if os_key and os.path.exists(groups_path):
        try:
            with open(groups_path, 'rb') as fh:
                read_by = json.loads(fh.read()).get('readBy', {}).get(os_key, [])
        except (OSError, ValueError):
            read_by = []
        dirs = [os.path.join(fonts_dir, g) for g in read_by if os.path.isdir(os.path.join(fonts_dir, g))]
        if dirs:
            return dirs
    if os.path.isdir(os.path.join(fonts_dir, os_dir)):
        return [os.path.join(fonts_dir, os_dir)]
    return [fonts_dir]


def _has_fonts(directories: List[str]) -> bool:
    for directory in directories:
        for _root, _dirs, files in os.walk(directory):
            if any(name.lower().endswith(FONT_FILE_SUFFIXES) for name in files):
                return True
    return False


def generate_fontconfig(executable_path: Union[str, Path], os_dir: str) -> Optional[str]:
    """
    A runtime fontconfig for an identity on `os_dir` ('linux', 'macos',
    'windows'), from the bundle beside the binary; None when the bundle ships
    no fonts for that OS.

    The bundled fonts.conf names its font directory relative to the working
    directory, which breaks when the launcher runs anywhere else, so a copy
    with absolute paths is written to the cache directory (not into the
    bundle, which is commonly read-only at launch). Loaded through
    FONTCONFIG_FILE it is the only config: the host's /etc/fonts rules, and so
    the host's fonts, are not read.
    """
    fonts_conf = build_file(executable_path, os.path.join('fontconfig', os_dir, 'fonts.conf'))
    fonts_dir = str(build_file(executable_path, 'fonts'))
    if not fonts_conf.exists():
        return None
    scan_dirs = _font_scan_dirs(fonts_dir, os_dir)
    # A bundle whose fonts were not restored still ships fonts.conf. Loading it
    # would leave the browser with no fonts at all.
    if not _has_fonts(scan_dirs):
        return None

    content = fonts_conf.read_text(encoding='utf-8').replace(
        '<dir prefix="cwd">fonts</dir>',
        '\n\t'.join(f'<dir>{d}</dir>' for d in scan_dirs),
    )
    cache_dir = INSTALL_DIR / 'fontconfig'
    cache_dir.mkdir(parents=True, exist_ok=True)
    runtime_conf = cache_dir / f'fonts-{hashlib.sha256(content.encode()).hexdigest()[:12]}.conf'
    if not runtime_conf.exists():
        runtime_conf.write_text(content, encoding='utf-8')
    return str(runtime_conf)


def config_env_vars(config_map: Dict[str, Any], chunk_size: Optional[int] = None) -> Dict[str, str]:
    """The config as CAMOU_CONFIG_1..N environment variables.

    Windows limits one variable to 32767 characters and, through some launch
    paths, to 2047, so the JSON is split there; elsewhere at 32767.
    """
    try:
        config_str = dumps(config_map)
    except (TypeError, ValueError) as e:
        raise InvalidPropertyType(f"The config cannot be serialized to JSON: {e}") from e
    if chunk_size is None:
        chunk_size = 2047 if OS_NAME == 'win' else 32767
    return {
        f'CAMOU_CONFIG_{(i // chunk_size) + 1}': config_str[i : i + chunk_size]
        for i in range(0, len(config_str), chunk_size)
    }


def get_env_vars(
    config_map: Dict[str, Any],
    user_agent_os: str,
    path: Optional[Union[str, Path]] = None,
) -> Dict[str, Union[str, float, bool]]:
    """
    Gets a dictionary of environment variables for Camouwolf: the config, and
    what the identity's OS needs from the process environment.

    `path` is the executable about to launch; its bundle's fontconfig is used.
    """
    env_vars: Dict[str, Union[str, float, bool]] = dict(config_env_vars(config_map))

    # Windows resolves the sin/cos/atan2 behind DOMMatrix.rotate and canvas
    # ctx.rotate to ucrtbase; every other host resolves them to its own libm,
    # which disagrees by 1 ULP. The browser carries a bit-exact replica behind
    # this variable (browser/patches/0018-ucrt-math.patch). An environment
    # variable because every process needs the answer, before any config exists.
    if user_agent_os == 'win' and OS_NAME != 'win':
        env_vars['CAMOUWOLF_UCRT_MATH'] = '1'

    # The browser installs `timezone` as its renderers' host zone (patch 0006).
    # TZ says the same to every other process of the browser, and to ICU before
    # any config is parsed, so no process can answer with the host's zone.
    # Windows does not read TZ.
    timezone = config_map.get('timezone')
    if timezone and OS_NAME != 'win':
        env_vars['TZ'] = timezone

    if OS_NAME == 'lin' and path:
        fontconfig = generate_fontconfig(path, OS_NAMES[user_agent_os])
        if fontconfig:
            env_vars['FONTCONFIG_FILE'] = fontconfig

    return env_vars


"""
Config validation
"""


def _load_properties(path: Optional[Union[str, Path]] = None) -> Dict[str, Dict[str, str]]:
    """
    Loads the config schema: property -> its entry. A build that ships its own
    properties.json beside the binary is validated against that one; otherwise
    the schema packaged with this library is used.
    """
    prop_file = PROPERTIES_FILE
    if path:
        shipped = build_file(path, 'properties.json')
        if shipped.exists():
            prop_file = shipped
    with open(prop_file, 'rb') as f:
        prop_list = json.loads(f.read())
    return {prop['property']: prop for prop in prop_list}


def validate_config(config_map: Dict[str, Any], path: Optional[Union[str, Path]] = None) -> None:
    """
    Validates the config map: every key must be one the browser reads, with a
    value of its type. An unknown key raises UnknownProperty.
    """
    properties = _load_properties(path=path)

    for key, value in config_map.items():
        entry = properties.get(key)
        if not entry:
            raise UnknownProperty(
                f"Unknown property '{key}': this Camouwolf build reads no such config key. "
                f'Known properties: {", ".join(sorted(properties))}'
            )
        expected_type = entry['type']
        if not validate_type(value, expected_type):
            raise InvalidPropertyType(
                f"Invalid type for property {key}. Expected {expected_type}, got {type(value).__name__}"
            )
        if expected_type == 'array' and not all(isinstance(item, str) for item in value):
            raise InvalidPropertyType(f'Invalid type for property {key}. Expected an array of strings.')
        if key == 'timezone':
            validate_timezone(value)
        if key in ('webGl:parameters', 'webGl2:parameters'):
            validate_webgl_parameters(key, value)
        if key == 'systemColors':
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in value.values()):
                raise InvalidPropertyType('Invalid systemColors: every value must be an 0xRRGGBB integer.')


def validate_webgl_parameters(key: str, parameters: Dict[str, Any]) -> None:
    """Every entry is a decimal pname and a scalar, or a list of 2 to 4 numbers
    (the typed arrays getParameter returns); the browser reads nothing else."""
    for pname, value in parameters.items():
        if not str(pname).isdigit():
            raise InvalidPropertyType(f'Invalid {key} key {pname!r}: expected a decimal GLenum.')
        is_array = isinstance(value, list) and 2 <= len(value) <= 4 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value
        )
        if not is_array and not isinstance(value, (bool, int, float, str)):
            raise InvalidPropertyType(
                f'Invalid {key}[{pname}]: expected a number, boolean, string or a list of 2 to 4 numbers, '
                f'got {type(value).__name__}.'
            )


def validate_type(value: Any, expected_type: str) -> bool:
    """
    Validates the type of the value.
    """
    if expected_type == 'bool':
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if expected_type == 'str':
        return isinstance(value, str)
    if expected_type == 'int':
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if expected_type == 'uint':
        return (isinstance(value, int) or (isinstance(value, float) and value.is_integer())) and value >= 0
    if expected_type == 'double':
        return isinstance(value, (float, int))
    if expected_type == 'array':
        return isinstance(value, list)
    if expected_type == 'dict':
        return isinstance(value, dict)
    return False


"""
Identity helpers
"""


def get_target_os(config: Dict[str, Any]) -> Literal['mac', 'win', 'lin']:
    """
    Gets the OS from the config if the user agent is set,
    otherwise returns the OS of the current system.
    """
    user_agent = config.get('navigator.userAgent')
    if user_agent:
        target = clienthints.ua_os(user_agent)
        if not target:
            raise ValueError('Could not determine OS from user agent')
        return target  # type: ignore[return-value]
    return OS_NAME


def check_valid_os(os: ListOrString) -> None:
    """
    Checks if the target OS is valid.
    """
    if not isinstance(os, str):
        for os_name in os:
            check_valid_os(os_name)
        return
    # Assert that the OS is lowercase
    if not os.islower():
        raise InvalidOS(f"OS values must be lowercase: '{os}'")
    # Assert that the OS is supported by Camouwolf
    if os not in ('windows', 'macos', 'linux'):
        raise InvalidOS(f"Camouwolf does not support the OS: '{os}'")


def check_os_policy(names: List[str], accepted: Optional[bool], browser_binary: Union[str, Path]) -> None:
    """Refuse an identity on an OS the browser at `browser_binary` does not render here."""
    if accepted:
        return
    host = OS_NAMES[OS_NAME]
    rendered = pro_renders(host) if is_pro_build(browser_binary) else [host]
    refuse_other_os([name for name in names if name not in rendered], host, WARNINGS_DATA)


PRO_NOT_AVAILABLE = (
    "rendering='pro' draws on a real GPU in the render farm, which needs Camouwolf Pro. Camouwolf Pro "
    "is not out yet; it will need a subscription. Until then use rendering='host' (this machine's own "
    "GPU, or software rendering) or rendering='spoofed' (another GPU's name, which a page can disprove)."
)


def check_pro_identity(os: ListOrString, config: Dict[str, Any], fingerprint: Optional[Dict[str, Any]]) -> None:
    """Refuse an identity Camouwolf Pro does not draw, whoever names it: `os`,
    the fingerprint or the user agent in `config`. Accepting the leaks does not
    help, since the browser has nothing else to draw it with."""
    claimed = {OS_KEYS[name] for name in ([os] if isinstance(os, str) else os)}
    if fingerprint is not None:
        claimed.add(fingerprint_os(fingerprint))
    if config.get('navigator.userAgent'):
        claimed.add(get_target_os(config))
    if OS_NAME != 'lin' or claimed != {'win'}:
        raise UnsupportedOSSpoof(
            'Camouwolf Pro draws a Windows identity on a Linux machine, and no other. '
            'Leave `os` out, or launch a standard build.'
        )


def check_rendering(rendering: Optional[str], passthrough: bool, names_hardware: Dict[str, Any]) -> None:
    """Refuse a `rendering` this launch's other options rule out. Whether the build has it is
    launch_options' to say, once it knows the build."""
    if rendering not in (None, 'host', 'spoofed', 'pro'):
        raise ValueError(f"rendering={rendering!r}: expected 'host', 'spoofed' or 'pro'")
    if rendering in (None, 'pro'):
        return
    if passthrough:
        raise ValueError(f'rendering={rendering!r} sets an identity, which passthrough=True launches without')
    named = [name for name, value in names_hardware.items() if value]
    if rendering == 'host' and named:
        raise ValueError(f"rendering='host' claims this machine's own GPU; it cannot be combined with {', '.join(named)}")


def redraw_device_memory(
    config: Dict[str, Any], target_os: str, drawn_cores: Any, caller_keys: AbstractSet[str]
) -> None:
    """Draw navigator.deviceMemory again when the core count it was drawn beside changed.

    Memory and cores are one machine's: a record's 0.5 GB beside the host's 16
    cores is a machine nobody owns. A memory the caller set is theirs, and the
    coherence check reports it.
    """
    if 'navigator.deviceMemory' in caller_keys or config.get('navigator.deviceMemory') is None:
        return
    cores = config.get('navigator.hardwareConcurrency')
    if cores == drawn_cores and not coherence.device_memory_misfit(config, target_os):
        return
    floor = coherence.min_device_memory(target_os, cores, config.get('webGl:renderer'))
    memory = draw_device_memory(
        target_os, cores, lambda value: value in coherence.PLAUSIBLE_DEVICE_MEMORY and value >= floor
    )
    config['navigator.deviceMemory'] = memory if memory is not None else floor


def warn_kept_incoherent(violations: List[coherence.Violation]) -> None:
    """
    Warns for each coherence violation the launch left in place because the
    caller set the values involved. Camouwolf does not overwrite what the caller
    passed, but an identity no real machine presents is detectable.
    """
    for violation in violations:
        if violation.kept:
            _warn_from_caller(
                WARNINGS_DATA['caller_value_incoherent'].format(
                    keys=', '.join(violation.kept), detail=violation.detail
                ),
                LeakWarning,
            )


def warn_manual_config(config: Dict[str, Any]) -> None:
    """
    Warns the user if they are manually setting properties that Camouwolf already sets internally.
    """
    if is_domain_set(config, 'navigator.languages'):
        LeakWarning.warn(WARNINGS_DATA['locale'], False)
    if is_domain_set(config, 'geolocation:', 'timezone'):
        LeakWarning.warn(WARNINGS_DATA['geolocation'], False)
    if any(key.startswith(('navigator.', 'userAgentData.')) and key != 'navigator.languages' for key in config):
        LeakWarning.warn(WARNINGS_DATA['navigator'], False)
    if is_domain_set(config, 'screen.', 'window.'):
        LeakWarning.warn(WARNINGS_DATA['viewport'], False)


def check_custom_fingerprint(fingerprint: Dict[str, Any]) -> None:
    """
    Asserts that the passed fingerprint is a Chrome fingerprint, and warns the
    user that passing their own fingerprint is not recommended.
    """
    user_agent = (fingerprint.get('navigator') or {}).get('userAgent') or ''
    if 'Chrome/' not in user_agent or re.search(r'Edg/|OPR/|Firefox/', user_agent):
        raise NonChromeFingerprint(
            'This fingerprint is not from Chrome '
            f'(user agent: {user_agent or "none"!r}). Camouwolf is Chromium; a fingerprint from another '
            'browser WILL lead to detection. Generate one with fpgen and browser="Chrome".'
        )
    LeakWarning.warn(WARNINGS_DATA['custom_fingerprint'], False)


def resolve_version(executable_path: Optional[Union[str, Path]] = None) -> str:
    """The Chromium version ('152.0.7977.42') of the build about to launch.

    The named executable's own version.json, or what the binary answers to
    --version; the installed release when no executable is named. A build that
    states no version raises, since claiming another build's would leak in the
    user agent and the client hints.
    """
    if not executable_path:
        return installed_verstr().split('-', 1)[0]
    version_file = build_file(executable_path, 'version.json')
    if version_file.exists():
        version = json.loads(version_file.read_bytes()).get('version')
        if isinstance(version, str) and re.fullmatch(r'\d+(\.\d+){1,3}', version):
            return version
    try:
        out = subprocess.run(  # nosec
            [str(executable_path), '--version'], capture_output=True, text=True, timeout=30, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f'Could not read the Chromium version of {executable_path}: {error}') from error
    match = re.search(r'\d+\.\d+\.\d+\.\d+', out)
    if not match:
        raise ValueError(
            f'{executable_path} states no Chromium version: it has no version.json beside it and '
            'answered --version with nothing recognisable.'
        )
    return match.group(0)


def browser_interface(executable_path: Union[str, Path]) -> int:
    """The browser interface of the build about to launch: its version.json's
    `interface`, which an install records from its release's manifest. A build
    that states none is interface 1, as a release from before manifests is."""
    version_file = build_file(executable_path, 'version.json')
    if not version_file.exists():
        return 1
    return int(json.loads(version_file.read_bytes()).get('interface', 1))


def build_product(executable_path: Union[str, Path]) -> str:
    """What the build claims to be: 'chromium' for the public build, 'chrome'
    for one built with Chrome emulation (version.json's `product`)."""
    version_file = build_file(executable_path, 'version.json')
    if not version_file.exists():
        return 'chromium'
    return json.loads(version_file.read_bytes()).get('product', 'chromium')


def keyboard_layout_map(target_os: str) -> Optional[List[str]]:
    """The navigator.keyboard.getLayoutMap() of a US QWERTY keyboard on the
    target OS, as "code=key" entries. None on macOS, where the host's map is
    left as it is."""
    if target_os == 'mac':
        return None
    entries = [f'Key{c.upper()}={c}' for c in 'abcdefghijklmnopqrstuvwxyz']
    entries += [f'Digit{d}={d}' for d in '0123456789']
    entries += [
        'Backquote=`', 'Minus=-', 'Equal==', 'BracketLeft=[', 'BracketRight=]', 'Backslash=\\',
        'Semicolon=;', "Quote='", 'Comma=,', 'Period=.', 'Slash=/',
        'IntlBackslash=\\' if target_os == 'win' else 'IntlBackslash=<',
    ]
    return entries


def languages_for(locale_config: Dict[str, Any]) -> Optional[List[str]]:
    """The language list for a resolved locale: every listed locale, or Chrome's
    own default list for the primary one (data/chrome-languages.json).

    The default is the list an off-the-record profile serves whatever the user
    set, so a Playwright context and a persistent one claim the same list."""
    listed = locale_config.get('locale:all')
    if listed:
        return [tag.strip() for tag in listed.split(',') if tag.strip()]
    language, region = locale_config.get('locale:language'), locale_config.get('locale:region')
    if not language:
        return None
    primary = f'{language}-{region}' if region else language
    # language_prefs.cc GetIncognitoLanguageList: a first language the table
    # lacks is followed by the en-US list.
    return list(CHROME_LANGUAGES['lists'].get(primary) or [primary, *CHROME_LANGUAGES['lists'][CHROME_LANGUAGES['fallback']]])


def write_chromium_prefs(user_data_dir: Union[str, Path], prefs: Dict[str, Any]) -> Path:
    """Merge `prefs` into the profile's Default/Preferences file.

    Keys are Chromium's dotted pref paths ("credentials_enable_service",
    "profile.default_content_setting_values.notifications") or nested dicts; a
    dotted key is expanded into the nested form Chromium stores.
    """
    path = Path(user_data_dir) / 'Default' / 'Preferences'
    try:
        current = json.loads(path.read_bytes())
    except (OSError, ValueError):
        current = {}

    def merge(target: Dict[str, Any], source: Dict[str, Any]) -> None:
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                merge(target[key], value)
            else:
                target[key] = value

    for key, value in prefs.items():
        nested: Any = value
        for part in reversed(str(key).split('.')):
            nested = {part: nested}
        merge(current, nested)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dumps(current).encode('utf-8'))
    return path


"""
What a set of launch options carries
"""


def _camou_config_blob(from_options: Dict[str, Any]) -> str:
    env = from_options.get('env') or {}
    chunks = [(int(k.rsplit('_', 1)[1]), v) for k, v in env.items() if re.fullmatch(r'CAMOU_CONFIG_\d+', k)]
    return ''.join(v for _, v in sorted(chunks))


def launch_config(from_options: Dict[str, Any]) -> Dict[str, Any]:
    """The config a set of launch options carries in its environment."""
    blob = _camou_config_blob(from_options)
    try:
        config = json.loads(blob) if blob else {}
    except ValueError:
        return {}
    return config if isinstance(config, dict) else {}


def launch_os(from_options: Dict[str, Any]) -> str:
    """The OS ('macos', 'windows' or 'linux') of the identity these launch
    options claim, the host's when they claim no user agent."""
    return OS_NAMES[get_target_os(launch_config(from_options))]


def launch_is_passthrough(from_options: Dict[str, Any]) -> bool:
    """Whether these launch options are a passthrough launch's: every drawn
    identity claims a user agent, and a passthrough launch draws none."""
    return 'navigator.userAgent' not in launch_config(from_options)


def launch_geolocation(from_options: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """The position these launch options place the browser at, as Playwright's
    `geolocation` option, or None."""
    return geolocation_of(launch_config(from_options))


def geolocation_of(config: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """The position an identity places its browser at, as Playwright's
    `geolocation` option, or None."""
    latitude, longitude = config.get('geolocation:latitude'), config.get('geolocation:longitude')
    if latitude is None or longitude is None:
        return None
    geolocation = {'latitude': latitude, 'longitude': longitude}
    if config.get('geolocation:accuracy'):
        geolocation['accuracy'] = config['geolocation:accuracy']
    return geolocation


def pinned_core_count(from_options: Dict[str, Any]) -> Optional[int]:
    """The core count the browser must be pinned to for these launch options,
    or None: the identity's navigator.hardwareConcurrency when this host can
    honour it (see cpu_affinity), so a page measuring parallelism sees the
    reported number."""
    from camoucore.cpu_affinity import host_cores, supported

    if not supported():
        return None
    value = launch_config(from_options).get('navigator.hardwareConcurrency')
    cores = host_cores()
    if isinstance(value, int) and cores and 1 <= value < len(cores):
        return value
    return None


"""
Context defaults
"""


# Playwright context options that would make one context's pages a different
# machine from its workers and request headers, which answer from the
# context's identity whatever Playwright emulates in a page.
PER_CONTEXT_IDENTITY_OPTIONS: Dict[str, str] = {
    'user_agent': "navigator.userAgent comes from the identity; NewContext draws a context's own",
    'is_mobile': 'Camouwolf only has desktop identities',
    'device_scale_factor': 'it changes the device pixel ratio without the screen the identity claims',
    'screen': 'the screen comes from the launch identity; use the `screen` launch option',
    'has_touch': 'the launch identity reports no touchscreen',
}


def per_context_identity_problems(kwargs: Dict[str, Any]) -> List[str]:
    """The context options in `kwargs` that would make a context's pages
    disagree with its identity, each with the reason."""
    return [
        f'{option}= cannot be set per context: {why}'
        for option, why in PER_CONTEXT_IDENTITY_OPTIONS.items()
        if kwargs.get(option) is not None
    ]


def refuse_per_context_identity(kwargs: Dict[str, Any]) -> None:
    """Raise IncoherentIdentity for a context option that would make a
    context's pages disagree with its identity."""
    problems = per_context_identity_problems(kwargs)
    if problems:
        raise IncoherentIdentity(
            '; '.join(problems)
            + ". Workers and request headers would still answer as the context's identity. "
            'NewContext draws a context its own.'
        )


def context_defaults(geolocation: Optional[Dict[str, float]], passthrough: bool = False) -> Any:
    """The adjustment every new_page()/new_context() of a Camouwolf browser gets.

    - no_viewport: Playwright's default 1280x720 viewport is a device-metrics
      override, which replaces the window size the identity launched with and
      reports the viewport as the screen. Without it the page reads the real
      window. A caller's viewport= or no_viewport= wins.
    - the host's own media features instead of Playwright's emulated ones.
    - the launch's geolocation (geoip, or geolocation:* in config) as the
      position a grant answers with. The permission stays at "prompt", as in
      a browser no site has asked yet; a granted one is a tell.
    - a LeakWarning for an option that gives the context another identity than
      the browser's (NewContext refuses those outright). A passthrough browser
      has no identity to contradict.
    """

    def adjust(kwargs: Dict[str, Any]) -> None:
        for problem in [] if passthrough else per_context_identity_problems(kwargs):
            _warn_from_caller(WARNINGS_DATA['per_context_identity'].format(problem=problem), LeakWarning)
        if 'viewport' not in kwargs and 'no_viewport' not in kwargs:
            kwargs['no_viewport'] = True
        for option, value in STOCK_MEDIA_DEFAULTS.items():
            kwargs.setdefault(option, value)
        if geolocation and 'geolocation' not in kwargs:
            kwargs['geolocation'] = dict(geolocation)

    return adjust


_LAUNCH_OPTIONS = '_camouwolf_launch_options'

# Patch 0031 sends a proxied context's WebRTC through the proxy; this keeps it to
# TCP there, with no UDP at all.
WEBRTC_BLOCK_SWITCH = '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'

# Camoucat's NewContext options that would name another browser build than the
# one running, which every context shares.
OTHER_BUILD_OPTIONS = ('preset', 'ff_version', 'chrome_version')


def keeps_ipv6(geo_config: Dict[str, Any], geoip_db: Optional[str], i_know_what_im_doing: Optional[bool]) -> bool:
    """Whether this host has a public IPv6 address that geolocates where the
    IPv4 identity does. Warns when it has one that does not."""
    ipv6 = public_ipv6()
    if ipv6 is None:
        return False
    try:
        ipv6_config = get_geolocation(ipv6, geoip_db=geoip_db).as_config()
    except UnknownIPLocation:
        ipv6_config = {}
    if all(ipv6_config.get(key) == geo_config.get(key) for key in ('timezone', 'locale:region')):
        return True
    LeakWarning.warn(WARNINGS_DATA['ipv6_elsewhere'], i_know_what_im_doing)
    return False


def refuse_context_options(context_kwargs: Dict[str, Any]) -> None:
    """Raise for a NewContext option a context cannot take: NotImplementedError
    for a Camoucat one naming another browser build than the one every context
    runs in, IncoherentIdentity for one its pages would contradict."""
    for option in OTHER_BUILD_OPTIONS:
        if context_kwargs.get(option) is not None:
            raise NotImplementedError(
                f'NewContext({option}=) is not implemented in Camouwolf: a context runs in the '
                "browser's own Chromium build. Launch another browser for another build."
            )
    refuse_per_context_identity(context_kwargs)


def launch_languages(from_options: Dict[str, Any]) -> Optional[List[str]]:
    """The language list these launch options give the browser."""
    for arg in from_options.get('args') or []:
        if str(arg).startswith('--accept-lang='):
            return str(arg).split('=', 1)[1].split(',')
    return None


def launch_full_version(from_options: Dict[str, Any]) -> str:
    """The Chromium version the launch's identity claims: the binary's, or the
    chrome_version milestone the launch was given."""
    full_version = resolve_version(from_options.get('executable_path'))
    claimed = re.search(r'Chrome/(\d+)', launch_config(from_options).get('navigator.userAgent') or '')
    if claimed and int(claimed[1]) != int(full_version.split('.', 1)[0]):
        return f'{int(claimed[1])}.0.0.0'
    return full_version


# Keys of the browser rather than of a machine, which a context keeps from the
# launch: its renderers read the context's config in place of the launch's.
BROWSER_KEYS = ('network:ipv4Only', 'allowAddonNewtab', 'instantAnimations', 'showcursor')


def context_identity(
    from_options: Dict[str, Any],
    *,
    proxy: Optional[Dict[str, str]] = None,
    os: Optional[str] = None,
    fingerprint: Optional[Dict[str, Any]] = None,
    config: Optional[Dict[str, Any]] = None,
    webgl_config: Optional[Tuple[str, str]] = None,
    webrtc_ip: Optional[str] = None,
    fonts: Optional[List[str]] = None,
    custom_fonts_only: Optional[bool] = None,
    locale: Optional[Union[str, List[str]]] = None,
    timezone_id: Optional[str] = None,
    i_know_what_im_doing: Optional[bool] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """A context's own identity and language list, drawn for the browser that
    `from_options` launched.

    The machine is drawn afresh on the launch's OS, screen, window and core
    count, which one browser process cannot vary. A proxied context is placed
    where the proxy exits, looked up through it; any other leaves from the
    browser's address and so keeps the launch's place and languages.
    """
    launch = launch_config(from_options)
    if not launch:
        raise ValueError('NewContext needs a browser launched by Camouwolf: a context identity is drawn to fit it')
    if launch_is_passthrough(from_options):
        raise ValueError(
            'NewContext draws a context its own identity, and a passthrough browser injects none. '
            'Use browser.new_context(), whose pages are this machine as the rest of the browser is.'
        )
    target_os = launch_os(from_options)
    if os is not None and os != target_os:
        raise ValueError(
            f'NewContext(os={os!r}): the browser launched as {target_os!r}, and its contexts share the '
            'fonts and maths library it launched with. Launch another browser for another OS.'
        )
    config = dict(config or {})
    if not i_know_what_im_doing:
        warn_manual_config(config)
    if timezone_id:
        config['timezone'] = timezone_id
    if webrtc_ip:
        config['webrtc:ipv4' if valid_ipv4(webrtc_ip) else 'webrtc:ipv6'] = webrtc_ip
    if not proxy:
        for key, value in launch.items():
            if key == 'timezone' or key.startswith(('geolocation:', 'webrtc:')):
                config.setdefault(key, value)
        locale = locale or launch_languages(from_options)
    canvas_noise = 'canvas:farblingToken' in launch
    # A context renders as its browser does: natively where the launch claims no
    # GPU, and beside an unfarbled canvas as the GPU the launch claims.
    launch_gpu = (launch.get('webGl:vendor'), launch.get('webGl:renderer'))
    # A Pro browser draws every context on the GPU its lease names.
    leased = pro.RENDER_FILE_ENV in (from_options.get('env') or {})
    if (leased or not canvas_noise) and fingerprint is None and launch_gpu in chrome_gpus(target_os):
        webgl_config = webgl_config or launch_gpu
    identity, languages, _ = draw_identity(
        config,
        os=target_os,
        webgl_config=webgl_config,
        geoip=bool(proxy),
        geoip_db=None,
        proxy=proxy,
        block_webrtc=WEBRTC_BLOCK_SWITCH in (from_options.get('args') or []),
        locale=locale,
        fingerprint=fingerprint,
        screen=None,
        window=None,
        fonts=fonts,
        custom_fonts_only=custom_fonts_only,
        pin_cpu_cores=None,
        full_version=launch_full_version(from_options),
        i_know_what_im_doing=i_know_what_im_doing,
        browser_binary=from_options['executable_path'],
        launch=launch,
        canvas_noise=canvas_noise,
        rendering='spoofed' if all(launch_gpu) else None,
    )
    if leased and (identity.get('webGl:vendor'), identity.get('webGl:renderer')) != launch_gpu:
        raise ValueError(
            f"NewContext: this browser draws every context on its lease's GPU, {launch_gpu[1]}, and this "
            f"identity claims {identity.get('webGl:renderer')}. Launch another browser for another GPU."
        )
    identity.update({k: launch[k] for k in BROWSER_KEYS if k in launch})
    # The browser serves navigator.languages from the context's language pref.
    identity.pop('navigator.languages', None)
    if not languages:
        raise ValueError('NewContext needs a locale: neither it nor the launch names one')
    return identity, languages


def new_context_options(
    context_kwargs: Dict[str, Any],
    identity: Dict[str, Any],
    proxy: Optional[Dict[str, str]] = None,
    geolocation: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """The new_context() options NewContext passes for a context with
    `identity`: the caller's, placed where the identity is."""
    storage_state = context_kwargs.get('storage_state')
    if isinstance(storage_state, (str, Path)):
        storage_state = json.loads(Path(storage_state).read_bytes())
    if storage_state and storage_state.get('origins'):
        # Playwright writes them from a page, and a context takes its identity
        # before its first renderer.
        raise ValueError(
            "NewContext(storage_state=) with origins' localStorage is not supported: set it from a "
            'page of the new context instead. Cookies alone are.'
        )
    options = dict(context_kwargs)
    if proxy:
        options['proxy'] = proxy
    # A position the caller gives is granted with it; the identity's own
    # (geoip's) is not, as a browser no site has asked yet has none granted.
    if geolocation:
        permissions = list(options.get('permissions') or [])
        if 'geolocation' not in permissions:
            permissions.append('geolocation')
        options['permissions'] = permissions
    geolocation = geolocation or geolocation_of(identity)
    if geolocation:
        options['geolocation'] = geolocation
    return options


def set_context_identity_params(context_id: str, identity: Dict[str, Any], languages: List[str]) -> Dict[str, Any]:
    """Target.setBrowserContextIdentity's parameters (patch 0034)."""
    return {
        'browserContextId': context_id,
        'identity': dumps(identity),
        'languages': languages,
    }


def created_context_id(before: Dict[str, Any], after: Dict[str, Any]) -> str:
    """The one browser context Target.getBrowserContexts lists in `after` and
    not in `before`."""
    new = set(after['browserContextIds']) - set(before['browserContextIds'])
    if len(new) != 1:
        raise RuntimeError(f'Expected one new browser context, found {len(new)}: was another made at the same time?')
    return new.pop()


def persistent_context_options(from_options: Dict[str, Any]) -> Dict[str, Any]:
    """Launch options for launch_persistent_context(). The launch itself creates
    the context, so the defaults new_context() would get go into the options."""
    options = dict(from_options)
    context_defaults(launch_geolocation(from_options), launch_is_passthrough(from_options))(options)
    return options


def warn_addons_without_profile(from_options: Dict[str, Any]) -> None:
    """Warn that a non-persistent launch carries extensions its contexts will
    not run."""
    if any(str(arg).startswith('--load-extension=') for arg in from_options.get('args') or []):
        _warn_from_caller(WARNINGS_DATA['addons_need_persistent_context'], RuntimeWarning)


def attach_context_defaults(browser: Any, from_options: Dict[str, Any]) -> None:
    """Give every new_page()/new_context() of `browser` Camouwolf's defaults,
    and keep the launch options NewContext draws a context's identity to fit."""
    _wrap_context_factories(
        browser, context_defaults(launch_geolocation(from_options), launch_is_passthrough(from_options))
    )
    driver_defaults.mark(browser)
    setattr(getattr(browser, '_impl_obj', browser), _LAUNCH_OPTIONS, from_options)


def headless_screen_info(config: Dict[str, Any]) -> Optional[str]:
    """Headless Chrome's --screen-info for the identity's screen, or None
    without one. Its own screen is 800x600, which its window manager fills on
    fullscreen and maximize; the page reads the identity's (patch 0004).
    Sizes and work-area insets are in device pixels."""
    width, height = config.get('screen.width'), config.get('screen.height')
    if not (width and height):
        return None
    dpr = float(config.get('window.devicePixelRatio') or 1)
    left, top = config.get('screen.availLeft') or 0, config.get('screen.availTop') or 0
    insets = {
        'workAreaLeft': left,
        'workAreaTop': top,
        'workAreaRight': width - left - (config.get('screen.availWidth') or width - left),
        'workAreaBottom': height - top - (config.get('screen.availHeight') or height - top),
    }
    # Chrome rounds a window's DIP size up from pixels, so the screen's pixels
    # are rounded down for a fullscreen window to measure the identity's screen.
    parts = [f'{math.floor(width * dpr + 1e-6)}x{math.floor(height * dpr + 1e-6)}', f'devicePixelRatio={dpr:g}',
             f'colorDepth={config.get("screen.colorDepth") or 24}']
    parts += [f'{name}={math.floor(value * dpr + 0.5)}' for name, value in insets.items() if value]
    return '--screen-info={' + ' '.join(parts) + '}'


def launch_options_of(browser: Any) -> Dict[str, Any]:
    """The launch options a Camouwolf browser was launched with."""
    from_options = getattr(getattr(browser, '_impl_obj', browser), _LAUNCH_OPTIONS, None)
    if from_options is None:
        raise ValueError('NewContext needs a browser from NewBrowser or Camouwolf: a context identity is drawn to fit it')
    return from_options


"""
Defaults and telemetry
"""


def launch_defaults(options: Dict[str, Any]) -> Dict[str, Any]:
    """`options` with each one the caller left unset taken from the defaults
    file (camouwolf.defaults.json), overlaid with the user's own."""
    return apply_defaults(load_defaults(PRODUCT, DEFAULTS_FILE), options)


def _with_launch_defaults(func: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(func)
    def wrapper(**kwargs: Any) -> Any:
        return func(**launch_defaults(kwargs))

    return wrapper


TELEMETRY_ENV = 'CAMOUWOLF_TELEMETRY'


def start_telemetry(target: Any, from_options: Dict[str, Any], setting: Optional[bool], persistent: bool) -> None:
    """Count anti-bot outcomes on every context of `target` (a Browser, or a
    persistent BrowserContext) when telemetry is on; see camoucore.telemetry
    for what is sent. Telemetry never fails a launch."""
    try:
        if not telemetry_enabled(PRODUCT, setting) or (from_options.get('env') or {}).get(TELEMETRY_ENV) == '0':
            return
        passthrough = launch_is_passthrough(from_options)
        telemetry = Telemetry(
            PRODUCT,
            version=package_version('camoucore'),
            browser_version=resolve_version(from_options['executable_path']),
            cross_os=not passthrough and launch_os(from_options) != OS_NAMES[OS_NAME],
            passthrough=passthrough,
            proxy=from_options.get('proxy'),
        )
        if persistent:
            telemetry.watch(target)
            target.on('close', lambda *_: telemetry.close())
        else:
            _wrap_context_factories(target, created=_never_raises(telemetry.watch))
            telemetry.watch_browser(target)
    except Exception:  # nosec
        pass


def _never_raises(func: Callable[..., Any]) -> Callable[..., Any]:
    def call(*args: Any) -> None:
        try:
            func(*args)
        except Exception:  # nosec
            pass

    return call


"""
Virtual displays
"""


def start_virtual_display(
    headless: Any, debug: Optional[bool], kwargs: Dict[str, Any]
) -> Tuple[Optional[VirtualDisplay], Any]:
    """Start the display headless='virtual' or 'virtual-gpu' asks for.

    Pops the display's own options from `kwargs` and points the launch at the
    display. Returns the display, or None, and the headless value to launch with.
    """
    gpu = kwargs.pop('gpu', None)
    require_gpu = kwargs.pop('require_gpu', None)
    if headless == 'virtual-gpu':
        display: VirtualDisplay = GpuDisplay(
            select_gpu(gpu), debug=bool(debug), require_gpu=require_gpu is not False
        )
        # The caller's own switches come after, and win.
        kwargs['args'] = [*GPU_SWITCHES, *(kwargs.get('args') or [])]
    elif gpu is not None or require_gpu is not None:
        raise ValueError("gpu and require_gpu apply to headless='virtual-gpu' only")
    elif headless == 'virtual':
        display = VirtualDisplay(PRODUCT, debug=bool(debug))
    else:
        return None, headless
    # launch_options sizes the display to the identity and starts it.
    kwargs['virtual_display'] = display
    return display, False


"""
The launch
"""


class PresetIdentity(NamedTuple):
    os: str
    webgl_config: Tuple[str, str]
    config: Dict[str, Any]


# A preset's fields and the config keys they set; the rest of the identity is
# drawn from an fpgen record of a machine with the preset's GPU.
_PRESET_KEYS = {
    'navigator': {'hardwareConcurrency': 'navigator.hardwareConcurrency', 'maxTouchPoints': 'navigator.maxTouchPoints'},
    'screen': {
        'width': 'screen.width', 'height': 'screen.height', 'colorDepth': 'screen.colorDepth',
        'availWidth': 'screen.availWidth', 'availHeight': 'screen.availHeight',
        'devicePixelRatio': 'window.devicePixelRatio',
    },
}


def preset_identity(preset: Dict[str, Any]) -> PresetIdentity:
    """The OS, GPU and recorded values of a Camoucat-format preset recorded
    from Chrome. Its user agent names only the OS: the version is the binary's."""
    if not isinstance(preset, dict):
        raise ValueError(f'fingerprint_preset must be a dict, not {type(preset).__name__}')
    user_agent = str((preset.get('navigator') or {}).get('userAgent') or '')
    if 'Chrome/' not in user_agent or 'Firefox/' in user_agent:
        raise NonChromeFingerprint(
            f'fingerprint_preset was not recorded from Chrome (its user agent is {user_agent!r}); '
            'a Firefox preset describes a browser Camouwolf is not'
        )
    target_os = clienthints.ua_os(user_agent)
    if target_os is None:
        raise ValueError(f'fingerprint_preset user agent {user_agent!r} names no desktop OS')
    webgl = preset.get('webgl') or {}
    if not (webgl.get('unmaskedVendor') and webgl.get('unmaskedRenderer')):
        raise ValueError('fingerprint_preset needs webgl.unmaskedVendor and webgl.unmaskedRenderer')
    config = {
        key: preset[section][field]
        for section, fields in _PRESET_KEYS.items()
        for field, key in fields.items()
        if preset.get(section, {}).get(field) is not None
    }
    if preset.get('timezone'):
        config['timezone'] = preset['timezone']
    return PresetIdentity(OS_NAMES[target_os], (webgl['unmaskedVendor'], webgl['unmaskedRenderer']), config)


def oses_for_cpu(cpu: Any, os: ListOrString) -> ListOrString:
    """The OSes in `os` that have `cpu`; ValueError when none does."""
    names = [os] if isinstance(os, str) else list(os)
    fits, errors = [], []
    for name in names:
        try:
            coherence.resolve_cpu(cpu, OS_KEYS.get(name, name))
            fits.append(name)
        except ValueError as e:
            errors.append(str(e))
    if not fits:
        raise ValueError(f'cpu={cpu!r}: ' + '; '.join(errors))
    return os if isinstance(os, str) else fits


# A proxy server without a scheme is an HTTP proxy, to Playwright and Chromium.
PROXY_DEFAULT_PORTS = {'socks5': 1080, 'http': 80, 'https': 443}

# The config key the browser reads a proxy's credentials from, by scheme.
PROXY_CREDENTIAL_KEYS = {
    'socks5': 'proxy:socks5Credentials',
    'http': 'proxy:httpCredentials',
    'https': 'proxy:httpCredentials',
}


def proxy_key(server: str) -> str:
    """The "host:port" the browser looks a proxy's credentials up by: the
    proxy's canonical host and port, as net::HostPortPair prints them."""
    scheme, host, port = Proxy.parse_server(server)
    host = host.strip('[]').lower()
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    host = f'[{host}]' if ':' in host else host
    return f'{host}:{port or PROXY_DEFAULT_PORTS[(scheme or "http").lower()]}'


# The first browser interface that reads proxy:httpCredentials. An older
# build ignores the key, so its HTTP proxy's challenge is left to Playwright.
HTTP_PROXY_CREDENTIALS_INTERFACE = 3


def split_proxy_credentials(
    proxy: Optional[Dict[str, str]], interface: int,
) -> Tuple[Optional[Dict[str, str]], Dict[str, Dict[str, Dict[str, str]]]]:
    """A proxy without its credentials, for Playwright, and the config that
    gives them to the browser instead. Playwright refuses SOCKS5 credentials
    for Chromium, and answers an HTTP proxy's challenge by intercepting every
    request, which turns the cache off; a browser of `interface` 3 or newer
    answers it itself."""
    if not proxy or not proxy.get('username'):
        return proxy, {}
    scheme = (Proxy.parse_server(proxy['server'])[0] or 'http').lower()
    if scheme not in PROXY_CREDENTIAL_KEYS:
        return proxy, {}
    if scheme != 'socks5' and interface < HTTP_PROXY_CREDENTIALS_INTERFACE:
        return proxy, {}
    username, password = proxy['username'], proxy.get('password') or ''
    if scheme == 'socks5':
        for field, value in (('username', username), ('password', password)):
            if not 1 <= len(value.encode()) <= 255:
                raise ValueError(f'A SOCKS5 {field} is 1 to 255 bytes (RFC 1929)')
    stripped = {k: v for k, v in proxy.items() if k not in ('username', 'password')}
    credentials = {proxy_key(proxy['server']): {'username': username, 'password': password}}
    return stripped, {PROXY_CREDENTIAL_KEYS[scheme]: credentials}


def masked_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """The config with proxy credentials masked, for printing."""
    masked = dict(config)
    for key in set(PROXY_CREDENTIAL_KEYS.values()):
        if config.get(key):
            masked[key] = {proxy: {'username': entry['username'], 'password': '***'}
                           for proxy, entry in config[key].items()}
    return masked


_PEM_CERTIFICATE = re.compile(r'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----', re.S)


def read_certificate_paths(config: Dict[str, Any]) -> None:
    """Move certificatePaths into certificates: each file's certificates, PEM
    or DER, as the base64 DER the browser trusts."""
    paths = config.pop('certificatePaths', None) or []
    certificates = [_PEM_CERTIFICATE.sub(lambda m: m[1], c) for c in config.get('certificates') or []]
    for path in paths:
        data = Path(path).read_bytes()
        bodies = _PEM_CERTIFICATE.findall(data.decode('latin-1'))
        certificates.extend(bodies or [base64.b64encode(data).decode()])
    if certificates:
        config['certificates'] = [re.sub(r'\s+', '', c) for c in certificates]


def speaks(language: str) -> Callable[[Any], bool]:
    """An fpgen condition on navigator.languages: the first is `language`'s."""
    wanted = language.split('-')[0].lower()

    def condition(value: Any) -> bool:
        return isinstance(value, (list, tuple)) and bool(value) and str(value[0]).split('-')[0].lower() == wanted

    return condition


# What fpgen raises when no recorded machine fits the constraints.
NO_RECORDED_MACHINE = (ValueError, RuntimeError)


def draw_fingerprint(
    os: Optional[ListOrString],
    screen: Optional[Screen],
    window: Optional[Tuple[int, int]],
    webgl_config: Optional[Tuple[str, str]],
    language: Optional[str] = None,
    cpu: Optional[Dict[str, str]] = None,
    cores: Optional[Callable[[Any], Optional[int]]] = None,
    fixed_cores: Optional[int] = None,
    served: Optional[AbstractSet[str]] = None,
) -> Dict[str, Any]:
    """Draw an fpgen Chrome fingerprint whose GPU the identity may claim.

    With `cpu`, a record of a machine that has that CPU (see launch_options).

    With `language`, a record of Chrome in that language where fpgen has one:
    a machine's voices and fonts follow the language its OS was installed in.

    Without `webgl_config`, any recorded hardware GPU on a backend its OS uses,
    and with `served` one of those renderers.
    With it, a record of exactly that device: its limits, screen and fonts are
    then the ones a machine with that GPU reported.

    `cores` maps a record's hardwareConcurrency to the count the launch will
    report (the host's, unless pinned). A Mac's GPU is checked against that
    count, not the record's: an Apple Silicon GPU on a 4-core host would claim
    a Mac no one makes. `fixed_cores` is that count when no record changes it
    (the host's, unpinned); fpgen then samples only Mac GPUs that fit it.
    """
    names = [os] if isinstance(os, str) else list(os or [])
    if webgl_config:
        vendor, renderer = webgl_config
        if not any((vendor, renderer) in chrome_gpus(name) for name in names):
            possible = sorted(pair for name in names for pair in chrome_gpus(name))
            raise ValueError(
                f'No recorded Chrome device with vendor {vendor!r} and renderer {renderer!r} on '
                f'{", ".join(names)}. Possible pairs: {possible}'
            )

        # fpgen hands a predicate the recorded value lowercased.
        wanted = (vendor.lower(), renderer.lower())

        def gpu(value: Any) -> bool:
            return isinstance(value, dict) and (
                str(value.get('vendor')).lower(), str(value.get('renderer')).lower()
            ) == wanted

    elif served is not None:
        # fpgen hands a predicate the recorded value lowercased.
        renderers = {renderer.lower() for renderer in served}

        def gpu(value: Any) -> bool:
            return usable_gpu(value) and str(value.get('renderer')).lower() in renderers

    else:
        gpu = usable_gpu

    if cpu is not None:
        claims = [(OS_KEYS[name], coherence.resolve_cpu(cpu, OS_KEYS[name])) for name in names]
        if webgl_config:
            misfits = [coherence.cpu_misfit(webgl_config[1], None, os_key, *claim) for os_key, claim in claims]
            if all(misfits):
                raise ValueError(f'cpu={cpu!r}: no machine has {misfits[0]}')
        any_gpu = gpu

        def gpu(value: Any) -> bool:
            return any_gpu(value) and any(
                not coherence.cpu_misfit(value.get('renderer'), None, os_key, *claim) for os_key, claim in claims
            )

    if fixed_cores is not None and (not names or 'mac' in {OS_KEYS.get(name, name) for name in names}):
        # fpgen hands a predicate the recorded value lowercased.
        misfits = frozenset(
            renderer.lower() for _vendor, renderer in chrome_gpus('mac')
            if coherence.machine_misfit(renderer, 'mac', fixed_cores, None, None)
        )
        if misfits:
            fitting_gpu = gpu

            def gpu(value: Any) -> bool:
                return fitting_gpu(value) and str(value.get('renderer')).lower() not in misfits

            if cpu is not None and names and not any(
                gpu({'vendor': vendor.lower(), 'renderer': renderer.lower()})
                for name in names for vendor, renderer in chrome_gpus(name)
            ):
                raise ValueError(
                    f'cpu={cpu!r}: no Mac with that CPU reports hardwareConcurrency {fixed_cores}, the core '
                    f'count this launch reports (the host\'s, unless pin_cpu_cores keeps a drawn one)'
                )

    conditions: Dict[str, Any] = {'gpu': gpu}
    if language:
        conditions['languages'] = speaks(language)
    for _ in range(MAX_FINGERPRINT_DRAWS):
        try:
            fingerprint = generate_fingerprint(window=window, screen=screen, os=os or None, **conditions)
        except (ValueError, StopIteration):
            if 'languages' not in conditions:
                raise
            # fpgen has no record of Chrome in this language on these machines
            # (its sampler raises StopIteration on a pairing it never recorded).
            # The draw is then a machine installed in another language.
            del conditions['languages']
            continue
        drawn_os = fingerprint_os(fingerprint)
        # Camouwolf builds are x86-64 desktops. fpgen also records Chrome on ARM
        # Linux ("Linux armv81", "Linux aarch64"), whose platform a build that
        # computes as x86-64 cannot back up.
        platform = (fingerprint.get('navigator') or {}).get('platform')
        if platform != clienthints.NAV_PLATFORM.get(drawn_os):
            continue
        if not usable_gpu(fingerprint.get('gpu'), drawn_os):
            continue
        if not readout_names(fingerprint, fingerprint['gpu']['renderer']):
            continue
        recorded_cores = (fingerprint.get('navigator') or {}).get('hardwareConcurrency')
        reported = cores(recorded_cores) if cores else None
        if coherence.machine_misfit(
            fingerprint['gpu']['renderer'], drawn_os, recorded_cores if reported is None else reported,
            (fingerprint.get('screen') or {}).get('width'), (fingerprint.get('screen') or {}).get('height'),
        ):
            continue
        if cpu is not None and coherence.cpu_misfit(
            fingerprint['gpu']['renderer'], recorded_cores if reported is None else reported,
            drawn_os, *coherence.resolve_cpu(cpu, drawn_os),
        ):
            continue
        return fingerprint
    raise RuntimeError(
        f'fpgen drew no desktop Chrome fingerprint with a usable GPU for os={os!r} in '
        f'{MAX_FINGERPRINT_DRAWS} draws'
    )


# The keys a context's identity takes from the launch's. The window is one
# window and its pixel ratio the display's, whichever context draws in it.
LAUNCH_GEOMETRY = ('screen.', 'window.')


def host_is_arm() -> bool:
    return platform.machine().lower() in ('arm64', 'aarch64')


def draw_identity(
    config: Dict[str, Any],
    *,
    os: Optional[ListOrString],
    webgl_config: Optional[Tuple[str, str]],
    geoip: Optional[Union[str, bool]],
    geoip_db: Optional[str],
    proxy: Optional[Dict[str, str]],
    block_webrtc: Optional[bool],
    locale: Optional[Union[str, List[str]]],
    fingerprint: Optional[Dict[str, Any]],
    screen: Optional[Screen],
    window: Optional[Tuple[int, int]],
    fonts: Optional[List[str]],
    custom_fonts_only: Optional[bool],
    pin_cpu_cores: Optional[bool],
    full_version: str,
    i_know_what_im_doing: Optional[bool],
    browser_binary: str,
    display_bound: Optional[Screen] = None,
    virtual_display: bool = False,
    launch: Optional[Dict[str, Any]] = None,
    cpu: Optional[Dict[str, str]] = None,
    recorded: Optional[Dict[str, Any]] = None,
    canvas_noise: Optional[bool] = None,
    rendering: Optional[str] = None,
    served: Optional[AbstractSet[str]] = None,
) -> Tuple[Dict[str, Any], Optional[List[str]], str]:
    """A whole identity: the config, its language list, and its OS.

    `config` holds the caller's keys, which win over drawn ones. With `launch`
    (the browser's own config) it is a context's identity: the screen, window
    and core count are the launch's, which one browser process cannot vary.
    `recorded` holds a preset's values, which stand as a caller's would except
    the core count.

    The canvas is farbled when `canvas_noise` says so or, left None, when the
    identity is on another OS than this host.

    `rendering` is launch_options'. An identity on the host's OS whose hardware
    the caller left open claims no GPU: the browser reports the one it renders
    on, which its pixels, limits and speed match by construction. 'spoofed'
    claims a recorded GPU there too. `served` holds the renderers a drawn GPU
    may have.
    """
    _caller_keys = frozenset(config)
    _user_set_screen_window = is_domain_set(config, 'screen.', 'window.')
    milestone = int(full_version.split('.', 1)[0])

    # ---- place: geoip, locale ---------------------------------------------
    locale_config: Dict[str, Any] = {}
    if geoip:
        geoip_allowed()  # Assert that geoip is allowed
        if geoip is True:
            geoip = public_ip(Proxy(**proxy).as_string()) if proxy else public_ip()
        geo_config = get_geolocation(geoip, geoip_db=geoip_db).as_config()
        for key, value in geo_config.items():
            if key.startswith('locale:'):
                locale_config[key] = value
            else:
                config.setdefault(key, value)
        # Without a proxy, a site that has an IPv6 address sees this host's,
        # not the IPv4 address the identity was drawn from. Keep IPv6 only when
        # it places the host where the identity does.
        if (
            launch is None
            and not proxy
            and valid_ipv4(geoip)
            and not keeps_ipv6(geo_config, geoip_db, i_know_what_im_doing)
        ):
            config['network:ipv4Only'] = True
        # Behind a proxy, WebRTC sees the network of a machine at the exit
        # (patch 0031): its one adapter has the exit's address.
        if proxy and not block_webrtc:
            config.setdefault('webrtc:ipv4' if valid_ipv4(geoip) else 'webrtc:ipv6', geoip)
    elif (
        proxy
        and 'localhost' not in proxy.get('server', '')
        and '127.0.0.1' not in proxy.get('server', '')
        and not is_domain_set(config, 'geolocation:')
    ):
        # This is a very bad idea; the warning cannot be silenced.
        LeakWarning.warn(WARNINGS_DATA['proxy_without_geoip'])

    if locale:
        locale_config = {}
        handle_locales(locale, locale_config)
    # Chrome serves navigator.languages and Accept-Language from one pref, which
    # --accept-lang sets, so the config does not repeat it: an off-the-record
    # context swaps the pref's list, and a pinned copy would then disagree.
    languages = config.get('navigator.languages') or languages_for(locale_config)

    # A caller who names the user agent themselves has pinned the identity.
    if launch is not None:
        # The window, and so the screen it sits on, is the browser's: a
        # context's machine is drawn with the launch's screen where fpgen has
        # one. A screen rescaled from a zoomed ratio (repair_device_pixel_ratio)
        # may be no record's, and any machine then stands under that geometry.
        screen = Screen(
            min_width=launch.get('screen.width'), max_width=launch.get('screen.width'),
            min_height=launch.get('screen.height'), max_height=launch.get('screen.height'),
        )
        window = None
    drawn = fingerprint is None and 'navigator.userAgent' not in config
    if drawn:
        # The core count the identity ends up reporting (below), which a drawn
        # Mac's GPU has to fit.
        from camoucore.cpu_affinity import supported as can_pin

        if launch is not None:
            fixed_cores = launch.get('navigator.hardwareConcurrency')
        elif 'navigator.hardwareConcurrency' in _caller_keys:
            fixed_cores = config['navigator.hardwareConcurrency']
        elif not (pin_cpu_cores and can_pin()):
            fixed_cores = reported_cores(None, can_pin=False)
        else:
            fixed_cores = None  # the pinned draw keeps its own count, capped

        def final_cores(drawn: Any) -> Optional[int]:
            if fixed_cores is not None:
                return fixed_cores
            return reported_cores(drawn, can_pin=bool(pin_cpu_cores))

        draw = partial(
            draw_fingerprint, os, window=window, webgl_config=webgl_config,
            language=languages[0] if languages else None, cpu=cpu, cores=final_cores,
            fixed_cores=fixed_cores if isinstance(fixed_cores, int) and not isinstance(fixed_cores, bool) else None,
            served=served,
        )
        try:
            fingerprint = draw(screen or display_bound)
        except NO_RECORDED_MACHINE:
            if launch is None:
                raise
            fingerprint = draw(None)
    elif fingerprint is not None:
        if webgl_config:
            raise ValueError('webgl_config draws the fingerprint; it cannot be combined with `fingerprint`')
        if not i_know_what_im_doing:
            check_custom_fingerprint(fingerprint)
        if window:
            fingerprint = {
                **fingerprint,
                'screen': dict(fingerprint.get('screen') or {}),
                'window': dict(fingerprint.get('window') or {}),
            }
            handle_window_size(fingerprint, *window)
    elif webgl_config:
        raise ValueError('webgl_config draws the fingerprint; it cannot be combined with a user agent in `config`')

    native = (
        drawn and rendering != 'spoofed' and not webgl_config and cpu is None
        and not is_domain_set(config, 'webGl:', 'webGl2:', 'webGpu:') and fingerprint_os(fingerprint) == OS_NAME
    )
    if native:
        fingerprint = {k: v for k, v in fingerprint.items() if k not in ('gpu', 'gpuInfo', 'webgl', 'webgl2')}
        # The CPU beside the browser's own GPU is the host's too.
        config.setdefault('userAgentData.architecture', 'arm' if host_is_arm() else 'x86')

    if fingerprint is not None:
        merge_into(
            config,
            from_fpgen(
                fingerprint, chrome_version=milestone, network_voices=build_product(browser_binary) == 'chrome'
            ),
        )
    if recorded:
        recorded = {k: v for k, v in recorded.items() if k not in _caller_keys}
        config.update(recorded)
        _caller_keys |= set(recorded) - {'navigator.hardwareConcurrency'}
        _user_set_screen_window = _user_set_screen_window or is_domain_set(recorded, 'screen.', 'window.')
    # Patch 0012 shows the host's voices only when the key is absent, so it is
    # always sent: the recorded list, or none, never the host's.
    config.setdefault('voices', [])

    target_os = get_target_os(config)
    if launch is None:  # a context's OS is its launch's, which passed
        check_os_policy([OS_NAMES[target_os]], i_know_what_im_doing, browser_binary)

    config.setdefault(
        'navigator.userAgent',
        clienthints.build_user_agent(
            clienthints.ChromeIdentity(milestone=milestone, full_version=full_version, os=target_os)
        ),
    )
    config.setdefault('navigator.platform', clienthints.NAV_PLATFORM[target_os])
    cpu_claim = coherence.resolve_cpu(cpu, target_os) if cpu is not None else None
    if cpu_claim:
        config.setdefault('userAgentData.architecture', cpu_claim[0])
    clienthints.fill_client_hints(config, target_os, full_version)

    # The core count a page can measure is the host's, unless the browser is
    # pinned to the drawn one.
    drawn_cores = config.get('navigator.hardwareConcurrency')
    if launch is not None:
        # Measurable parallelism is the process's, pinned or not.
        config['navigator.hardwareConcurrency'] = launch.get('navigator.hardwareConcurrency')
    elif 'navigator.hardwareConcurrency' not in _caller_keys:
        fix_hardware_concurrency(config, can_pin=bool(pin_cpu_cores))
    redraw_device_memory(config, target_os, drawn_cores, _caller_keys)
    if cpu_claim:
        misfit = coherence.cpu_misfit(
            config.get('webGl:renderer'), config.get('navigator.hardwareConcurrency'), target_os, *cpu_claim
        )
        if misfit:
            raise ValueError(f'cpu={cpu!r}: no machine has {misfit}')

    # ---- fonts -------------------------------------------------------------
    if custom_fonts_only:
        if not fonts:
            raise ValueError('custom_fonts_only=True needs `fonts`')
        LeakWarning.warn(WARNINGS_DATA['custom_fonts_only'], i_know_what_im_doing)
        config['fonts'] = list(dict.fromkeys(fonts))
    elif fonts:
        base = config.get('fonts') or ESSENTIAL_FONTS[target_os]
        config['fonts'] = list(dict.fromkeys([*base, *fonts]))

    # ---- devices, keyboard, colours ---------------------------------------
    config.setdefault('mediaDevices:enumerated', list(DEFAULT_MEDIA_DEVICES[target_os]))
    # A desktop on mains power, as Chrome reports one with no battery. A frozen
    # discharging level would be the tell; a caller can still claim one.
    config.setdefault('battery:charging', True)
    config.setdefault('battery:level', 1)
    layout = keyboard_layout_map(target_os)
    if layout:
        config.setdefault('keyboard.layoutMap', layout)
    colors = SYSTEM_COLORS.get(OS_NAMES[target_os])
    if colors:
        # Windows changed its highlight colour in the builds that report 19.
        major = str(config.get('userAgentData.platformVersion') or '').split('.')[0]
        config.setdefault('systemColors', {**colors, **SYSTEM_COLORS.get(f'{OS_NAMES[target_os]}-{major}', {})})

    # ---- canvas ------------------------------------------------------------
    # Canvas pixels are the host's rendering. On another OS Brave's farbling
    # (patch 0047) hides the host's hash; on the host's OS farbling is itself
    # the tell a page can see (ci/tribal-rules.yml: no-readback-noise).
    if canvas_noise is None:
        canvas_noise = target_os != OS_NAME
        if canvas_noise:
            LeakWarning.warn(WARNINGS_DATA['canvas_noise'], i_know_what_im_doing)
    if canvas_noise:
        config.setdefault('canvas:farblingToken', secrets.token_hex(16))

    # ---- geometry ----------------------------------------------------------
    if launch is not None:
        for key in [k for k in config if k.startswith(LAUNCH_GEOMETRY)]:
            del config[key]
        config.update({k: v for k, v in launch.items() if k.startswith(LAUNCH_GEOMETRY)})
    elif not _user_set_screen_window:
        coherence.repair_device_pixel_ratio(
            config, target_os, keep=('window.outerWidth', 'window.outerHeight') if window else ()
        )
        raise_screen_to_modern_floor(config)
        coherence.repair_screen_orientation(config)
        bound_w = bound_h = None
        if display_bound is not None:
            # A virtual display is measured in device pixels, and the window
            # renders at the identity's ratio.
            scale = float(config.get('window.devicePixelRatio') or 1) if virtual_display else 1.0
            bound_w, bound_h = int(display_bound.max_width / scale), int(display_bound.max_height / scale)
            clamp_screen_to_display(config, bound_w, bound_h)
        if target_os == 'mac':
            fit_mac_screen(config, bound_w, bound_h, config.get('webGl:renderer'))
        fix_screen_no_taskbar(config, target_os)
        clamp_window_dimensions(config)
        clamp_window_position(config)
        snap_window_to_device_pixels(config)

    # ---- coherence ---------------------------------------------------------
    kept = _caller_keys
    if launch is not None:
        kept |= {k for k in config if k.startswith(LAUNCH_GEOMETRY)} | {'navigator.hardwareConcurrency'}
    violations = coherence.apply(config, target_os, keep=kept)
    warn_kept_incoherent(violations)
    fatal = [v for v in violations if v.rule in coherence.FATAL_RULES]
    if fatal and not i_know_what_im_doing:
        raise IncoherentIdentity(
            'Camouwolf refuses to launch an identity that contradicts itself:\n  - '
            + '\n  - '.join(v.detail for v in fatal)
            + '\nFix `config`, or pass i_know_what_im_doing=True to launch anyway.'
        )

    identity_cpu = coherence.cpu_identity(
        config.get('webGl:renderer'), config.get('navigator.hardwareConcurrency'), target_os,
        config.get('userAgentData.architecture'), cpu_claim[1] if cpu_claim else None,
    )
    if identity_cpu and not native:
        config.setdefault('cpu:identity', identity_cpu)
    # The architecture, not cpu:identity: that is unset where any x86 maker fits.
    if config.get('userAgentData.architecture') == 'x86' and host_is_arm():
        LeakWarning.warn(WARNINGS_DATA['x86_identity_on_arm'], i_know_what_im_doing)

    validate_config(config, path=browser_binary)

    return config, languages, target_os


@_with_launch_defaults
def launch_options(
    *,
    config: Optional[Dict[str, Any]] = None,
    os: Optional[ListOrString] = None,
    block_images: Optional[bool] = None,
    block_webrtc: Optional[bool] = None,
    block_webgl: Optional[bool] = None,
    disable_coop: Optional[bool] = None,
    instant_animations: Optional[bool] = None,
    show_cursor: Optional[bool] = None,
    webgl_config: Optional[Tuple[str, str]] = None,
    cpu: Optional[Dict[str, str]] = None,
    geoip: Optional[Union[str, bool]] = None,
    geoip_db: Optional[str] = None,
    humanize: HumanizeSetting = None,
    locale: Optional[Union[str, List[str]]] = None,
    addons: Optional[List[str]] = None,
    fonts: Optional[List[str]] = None,
    custom_fonts_only: Optional[bool] = None,
    exclude_addons: Optional[List[DefaultAddons]] = None,
    screen: Optional[Screen] = None,
    window: Optional[Tuple[int, int]] = None,
    fingerprint: Optional[Dict[str, Any]] = None,
    fingerprint_preset: Optional[Union[bool, Dict[str, Any]]] = None,
    chrome_version: Optional[int] = None,
    ff_version: Optional[int] = None,
    headless: Optional[bool] = None,
    main_world_eval: Optional[bool] = None,
    allow_addon_new_tab: Optional[bool] = None,
    executable_path: Optional[Union[str, Path]] = None,
    browser: Optional[str] = None,
    chromium_prefs: Optional[Dict[str, Any]] = None,
    firefox_user_prefs: Optional[Dict[str, Any]] = None,
    proxy: Optional[Dict[str, str]] = None,
    enable_cache: Optional[bool] = None,
    args: Optional[List[str]] = None,
    env: Optional[Dict[str, Union[str, float, bool]]] = None,
    i_know_what_im_doing: Optional[bool] = None,
    debug: Optional[bool] = None,
    virtual_display: Optional[Union[str, VirtualDisplay]] = None,
    virtual_display_size: Optional[Tuple[int, int]] = None,
    pin_cpu_cores: Optional[bool] = None,
    canvas_noise: Optional[bool] = None,
    rendering: Optional[str] = None,
    passthrough: Optional[bool] = None,
    telemetry: Optional[bool] = None,
    **launch_options: Any,
) -> Dict[str, Any]:
    """
    Builds the Playwright launch options for a Camouwolf browser.
    Accepts all Playwright Chromium launch options, along with the following.
    An option left unset takes its value from camouwolf.defaults.json and the
    user's own defaults file (`camouwolf defaults`).

    Parameters:
        config (Optional[Dict[str, Any]]):
            Camouwolf properties to use; they win over generated values. An
            unknown key raises UnknownProperty (see data/properties.json).
        os (Optional[ListOrString]):
            Operating system of the identity: "windows", "macos", "linux", or a
            list to choose from. Defaults to this machine's own OS; a Pro build
            claims Windows, on a Linux machine, and no other. Another OS needs
            Camouwolf Pro, which renders it: a standard build raises
            UnsupportedOSSpoof unless `i_know_what_im_doing=True`, and takes this
            machine's OS from a list that names it.
        block_images (Optional[bool]):
            Whether to block all images.
        block_webrtc (Optional[bool]):
            Keep WebRTC to TCP through the proxy, with no UDP. Without it, a
            proxied launch's WebRTC is a machine's at the proxy's exit: UDP
            goes through a SOCKS5 proxy's relay, and through no other proxy.
        block_webgl (Optional[bool]):
            Whether to block WebGL. To prevent leaks, only use this for special cases.
        disable_coop (Optional[bool]):
            Ignore Cross-Origin-Opener-Policy headers, so a popup a COOP page
            opens keeps its opener. A COOP page is then not crossOriginIsolated,
            which it can read, so it warns.
        instant_animations (Optional[bool]):
            Finish every finite CSS and Web Animation at once. A page reads the
            zero duration back, so it warns.
        show_cursor (Optional[bool]):
            Show where automation clicks, with DevTools' click visualization:
            a ripple at each mouse or pointer press, painted in the overlay a
            page cannot read. Screenshots and a watched window show it.
        geoip (Optional[Union[str, bool]]):
            Calculate longitude, latitude, timezone, country, & locale based on the IP address.
            Pass the target IP address to use, or `True` to find the IP address automatically.
        geoip_db (Optional[str]):
            Name of the GeoIP database to use (e.g., "GeoIP AIO by daijro").
        humanize (Optional[Union[bool, dict]]):
            Driver-side humanization. True is `myuri()` on every channel; a dict takes
            `myuri()` or `raw()` from `camouwolf.humanize` per channel.
            Applied by Camouwolf()/NewBrowser(); only validated here.
        locale (Optional[Union[str, List[str]]]):
            Locale(s) to use. The first is the browser's UI and Intl locale; all
            of them are navigator.languages and the Accept-Language header. One
            locale claims Chrome's default list for it ("de-DE" is de-DE, de,
            en-US, en). A non-persistent context serves that default for the
            first of a longer list, as Chrome does off the record.
        addons (Optional[List[str]]):
            Unpacked Chrome extensions (directories holding a manifest.json) to load.
            Chromium runs extensions in the browser's own profile only: use
            persistent_context=True. Contexts of a non-persistent launch are
            incognito-like and run none (the launch warns).
        fonts (Optional[List[str]]):
            Font families to report installed, in addition to the identity's own.
        custom_fonts_only (Optional[bool]):
            Report only `fonts` installed, without the identity's own.
        exclude_addons (Optional[List[DefaultAddons]]):
            Default addons to exclude. Passed as a list of camouwolf.DefaultAddons enums.
        screen (Optional[Screen]):
            Constrains the screen dimensions of the generated fingerprint.
        window (Optional[Tuple[int, int]]):
            Set a fixed outer window size instead of the fingerprint's.
        fingerprint (Optional[Dict[str, Any]]):
            An fpgen Chrome fingerprint to use instead of drawing one.
        fingerprint_preset (Optional[Union[bool, Dict[str, Any]]]):
            A device recorded from real Chrome, in Camoucat's preset format:
            {"navigator": {"userAgent", "hardwareConcurrency", "maxTouchPoints"},
            "screen": {"width", "height", "colorDepth", "availWidth",
            "availHeight", "devicePixelRatio"}, "webgl": {"unmaskedVendor",
            "unmaskedRenderer"}, "timezone"}. The rest is drawn from an fpgen
            record of a machine with that GPU, and the version is the binary's.
            True raises ValueError: no Chrome presets are bundled.
        chrome_version (Optional[int]):
            Chromium milestone to claim. Defaults to the browser's own; another
            one disagrees with what the binary can do, and warns.
        ff_version (Optional[int]):
            Camoucat's option; raises NotImplementedError naming chrome_version.
        headless (Optional[bool]):
            Whether to run Chromium's own headless mode. Defaults to False.
            On Linux, passing headless='virtual' to Camouwolf, AsyncCamouwolf or
            launch_server runs a headed browser on Xvfb, and
            headless='virtual-gpu' on a headless Xorg server bound to one GPU.
        main_world_eval (Optional[bool]):
            Accepted for Camoucat compatibility. Playwright evaluates in the
            page's main world on Chromium, with or without the "mw:" prefix,
            which JavaScript reads as a label.
        allow_addon_new_tab (Optional[bool]):
            Let extensions open tabs and windows of their own (chrome.tabs.create,
            chrome.windows.create, an options page). Off by default, so
            automation sees only the pages it opened.
        executable_path (Optional[Union[str, Path]]):
            Custom Camouwolf browser executable path. CAMOUWOLF_EXECUTABLE_PATH
            in the environment does the same.
        browser (Optional[str]):
            Select a specific installed browser version ("official/alpha.1", ...).
        chromium_prefs (Optional[Dict[str, Any]]):
            Chromium preferences, merged into the profile's Preferences file
            before launch. Needs a persistent context (`user_data_dir`);
            without one it raises ValueError.
        firefox_user_prefs (Optional[Dict[str, Any]]):
            Camoucat's option; raises NotImplementedError naming chromium_prefs and args.
        proxy (Optional[Dict[str, str]]):
            Proxy to use for the browser.
            Note: If geoip is True, a request will be sent through this proxy to find the target IP.
            A proxy's username and password go to the browser, which answers
            the proxy's challenge itself (RFC 1929 for socks5://, a 407 for
            http:// and https://). They travel in the config's environment
            variables, never on the command line, and Playwright never sees
            them, so it does not intercept requests (and turn the cache off)
            to answer the challenge.
        enable_cache (Optional[bool]):
            Keep the HTTP cache. On by default: every real browser has one, and
            a page sees a missing cache in what it re-fetches and revalidates.
        args (Optional[List[str]]):
            Arguments to pass to the browser. Automation markers and switches
            that change web-visible behaviour are dropped; a switch that would
            contradict the identity (--user-agent, --lang, --window-size, ...)
            raises ValueError.
        env (Optional[Dict[str, Union[str, float, bool]]]):
            Environment variables to set.
        debug (Optional[bool]):
            Prints the config being sent to Camouwolf, with proxy credentials
            masked, and has the browser log to stderr (--enable-logging=stderr).
        virtual_display (Optional[Union[str, VirtualDisplay]]):
            Virtual display number. Ex: ':99'. This is handled by Camouwolf & AsyncCamouwolf,
            which pass a display not yet started; it is sized to the identity and started here.
        virtual_display_size (Optional[Tuple[int, int]]):
            The virtual display's size in device pixels; the identity's screen,
            at its devicePixelRatio, is kept within it.
        pin_cpu_cores (Optional[bool]):
            Keep the fingerprint's own core count by pinning the browser to that
            many cores. Off by default: the host's count is reported.
        webgl_config (Optional[Tuple[str, str]]):
            Use a specific WebGL vendor/renderer pair. It must be one fpgen has
            recorded from Chrome on `os` (camouwolf.webgl.chrome_gpus); the
            whole identity is then drawn from a machine with that GPU.
        cpu (Optional[Dict[str, str]]):
            The CPU the identity claims: {'arch': 'x86' or 'arm', 'manufacturer':
            ...}, either key optional (a manufacturer implies its arch). It is
            Sec-CH-UA-Arch, and the GPU is drawn from machines with that CPU.
            Manufacturers: windows x86 intel or amd, arm qualcomm; macos x86
            intel, arm apple; linux x86 intel or amd. The browser still computes
            as the host's x86-64 CPU does.
        canvas_noise (Optional[bool]):
            Farble canvas readback as Brave does (canvas:farblingToken). Left
            None, it is on, with a warning, only when the identity is on
            another OS than this host.
        rendering (Optional[str]):
            What draws WebGL, WebGPU and canvas, and which GPU a page is told of.
            'host': this machine's own GPU, or software rendering where it has
            none, under its real name. Needs an identity on this host's OS.
            'spoofed': rendered the same way, but named as a GPU recorded from
            another machine; a page that tests that GPU's limits or speed can
            tell. 'pro': a real GPU in the render farm, settled before the browser
            starts; the one rendering a Camouwolf Pro build has, and its default.
            A standard build raises ProNotAvailable. Left None on one, it is
            'host' for an identity on this host's OS that names no GPU or CPU,
            else 'spoofed'.
        i_know_what_im_doing (Optional[bool]):
            Silence warnings, and drop conflicting switches instead of refusing them.
            Also accepts an identity on another OS than this machine's.
        passthrough (Optional[bool]):
            Launch with this machine's own fingerprint: no identity is drawn and
            no identity config, font set, timezone, window size or language is
            sent. Behaviour options still apply. An identity option (os, locale,
            geoip, config, ...) alongside it raises ValueError.
        telemetry (Optional[bool]):
            Report anonymous anti-bot outcome counts per proxy provider (see the
            README). Applied by Camouwolf()/NewBrowser(); CAMOUWOLF_TELEMETRY=0
            or DO_NOT_TRACK=1 turns it off too.
        **launch_options (Dict[str, Any]):
            Additional Playwright Chromium launch options.
    """
    if passthrough:
        options = locals()
        check_passthrough(PRODUCT, {name: options[name] for name in IDENTITY_OPTIONS})
    check_rendering(rendering, passthrough=bool(passthrough), names_hardware={
        'webgl_config': webgl_config, 'cpu': cpu, 'fingerprint': fingerprint, 'fingerprint_preset': fingerprint_preset,
        'config': is_domain_set(config or {}, 'navigator.userAgent', 'userAgentData.architecture', 'cpu:', 'webGl:', 'webGl2:', 'webGpu:'),
    })

    # ---- options with no Chromium equivalent ------------------------------
    if firefox_user_prefs:
        raise NotImplementedError(
            'firefox_user_prefs has no Chromium equivalent. Pass command-line switches in `args`, or '
            'Chromium preferences in `chromium_prefs` together with persistent_context=True and a user_data_dir.'
        )
    if ff_version is not None:
        raise NotImplementedError("ff_version is Camoucat's option. Use chrome_version (a Chromium milestone).")
    if fingerprint_preset is True:
        raise ValueError(
            'fingerprint_preset=True picks a bundled preset, and Camouwolf bundles none: Camoucat\'s '
            'presets are recorded from Firefox. Pass a preset recorded from Chrome as a dict, or leave '
            'it unset to draw an fpgen fingerprint.'
        )
    preset = preset_identity(fingerprint_preset) if fingerprint_preset else None
    # main_world_eval: nothing to switch on. See the docstring.

    # The launch fills these in, so it works on copies: a caller's mapping
    # reused for a second launch would otherwise carry the first identity's
    # values in, as if the caller had set them.
    config = dict(config or {})
    addons = list(addons or [])
    args = list(args or [])
    read_certificate_paths(config)

    if headless is None:
        headless = False
    if i_know_what_im_doing is None:
        i_know_what_im_doing = False
    normalize_humanize(humanize)

    # Keep per-launch overrides isolated from the process environment and from
    # mappings supplied by callers. In particular, DISPLAY must not outlive the
    # virtual display that owns it.
    env = dict(environ) if env is None else dict(env)
    ensure_browser_profile_dir(env)
    # Chromium built without Google's keys says so in a bar on the startup tab,
    # which takes its height from the page. 'no' is Chromium's own way to turn it off.
    env.setdefault('GOOGLE_API_KEY', 'no')

    # ---- the binary --------------------------------------------------------
    # CAMOUWOLF_EXECUTABLE_PATH points every launch at a specific build without
    # threading the path through each call site.
    _env_executable = environ.get('CAMOUWOLF_EXECUTABLE_PATH', '').strip()
    if browser:
        if executable_path or _env_executable:
            raise ValueError(
                f'browser={browser!r} selects an installed build, but '
                f'{"executable_path" if executable_path else "CAMOUWOLF_EXECUTABLE_PATH"} '
                'names a binary too. Pass one of them.'
            )
        executable_path = selected_launch_path(browser)
    elif executable_path is None and _env_executable:
        executable_path = _env_executable
    if executable_path is not None:
        executable_path = Path(abspath(str(executable_path)))
    elif rendering == 'pro' and not get_active_path():
        # What would be downloaded is a standard build.
        raise ProNotAvailable(PRO_NOT_AVAILABLE)
    # launch_path() downloads the browser when none is installed.
    browser_binary = str(executable_path) if executable_path else launch_path()
    pro_build = pro.read_build(browser_binary)
    if pro_build:
        pro.refuse_local_rendering(rendering, passthrough, virtual_display)
    elif rendering == 'pro':
        raise ProNotAvailable(PRO_NOT_AVAILABLE)
    browser_proxy, proxy_credentials = split_proxy_credentials(proxy, browser_interface(browser_binary))
    warn_if_package_outdated()

    # ---- headless rendering ------------------------------------------------
    # Headed renders on the host's GPU where it has one; so does headless, when a
    # launch through EGL reads a hardware renderer. Without one, Chrome turns
    # WebGL off on EGL rather than fall back, so headless keeps SwiftShader.
    # A Pro build renders on neither, and the host's GPU is not asked.
    if (
        headless is True
        and not pro_build
        and OS_NAME == 'lin'
        and not any(a.startswith(('--use-angle=', '--use-gl=')) for a in args)
        and renders_on_hardware(host_gpu(browser_binary, True, env, [HEADLESS_GPU_SWITCH, *args]))
    ):
        args.insert(0, HEADLESS_GPU_SWITCH)

    # ---- display -----------------------------------------------------------
    owned_display = virtual_display if isinstance(virtual_display, VirtualDisplay) else None
    if owned_display and owned_display.fixed:
        virtual_display_size = owned_display.size
    if virtual_display:
        if not owned_display:
            env['DISPLAY'] = virtual_display
        # The virtual display is X11. A host session that exports
        # WAYLAND_DISPLAY would otherwise send the window to the real desktop.
        env['GDK_BACKEND'] = 'x11'
        env.pop('WAYLAND_DISPLAY', None)
        args.insert(0, '--ozone-platform=x11')

    # ---- the identity ------------------------------------------------------
    if passthrough:
        # The host's own device: no identity, so nothing to place, size or name.
        warn_passthrough(PRODUCT, proxy, i_know_what_im_doing)
        languages, target_os = None, OS_NAME
    else:
        if not i_know_what_im_doing:
            warn_manual_config(config)
        if preset:
            if os or webgl_config or fingerprint is not None:
                raise ValueError('fingerprint_preset names the OS and GPU; it cannot be combined with os, '
                                 'webgl_config or fingerprint')
            os, webgl_config = preset.os, preset.webgl_config
        host = OS_NAMES[OS_NAME]
        if pro_build:
            os = os or 'windows'
        if os:
            check_valid_os(os)
        elif webgl_config and cpu is None:
            raise ValueError('OS must be set when using webgl_config')
        if rendering == 'host':
            if os and os not in (host, [host]):
                raise ValueError(f"rendering='host' needs an identity on this host's OS, {host}; got os={os!r}")
            os = host
        elif rendering == 'spoofed':
            LeakWarning.warn(WARNINGS_DATA['spoofed_gpu'], i_know_what_im_doing)
        os_asked = bool(os)
        if cpu is not None:
            os = oses_for_cpu(cpu, os or pro_renders(host))
        served = None
        if pro_build:
            check_pro_identity(os, config, fingerprint)
            served = pro.served_gpus(pro_build)
            if webgl_config:
                pro.check_served(webgl_config[1], served)
        else:
            os = standard_identity_os(os, host, WARNINGS_DATA, i_know_what_im_doing, asked=os_asked)

        # The identity has to match the Chromium that actually runs.
        full_version = resolve_version(browser_binary)
        if chrome_version is not None and int(chrome_version) != int(full_version.split('.', 1)[0]):
            LeakWarning.warn(WARNINGS_DATA['chrome_version'], i_know_what_im_doing)
            full_version = f'{int(chrome_version)}.0.0.0'

        # A real display bounds the screen the identity may claim; so does a
        # virtual one of fixed size, which the real window has to fit on. One the
        # launcher sizes is fitted to the identity instead.
        display_bound: Optional[Screen] = None
        if headless is not True:
            if virtual_display_size:
                display_bound = Screen(max_width=virtual_display_size[0], max_height=virtual_display_size[1])
            elif not virtual_display and has_display(env):
                display = largest_display()
                if display:
                    display_bound = Screen(max_width=display.width, max_height=display.height)

        config, languages, target_os = draw_identity(
            config,
            os=os,
            webgl_config=webgl_config,
            geoip=geoip,
            geoip_db=geoip_db,
            proxy=proxy,
            block_webrtc=block_webrtc,
            locale=locale,
            fingerprint=fingerprint,
            screen=screen,
            window=window,
            fonts=fonts,
            custom_fonts_only=custom_fonts_only,
            pin_cpu_cores=pin_cpu_cores,
            full_version=full_version,
            i_know_what_im_doing=i_know_what_im_doing,
            browser_binary=browser_binary,
            display_bound=display_bound,
            virtual_display=bool(virtual_display),
            cpu=cpu,
            recorded=preset.config if preset else None,
            canvas_noise=canvas_noise,
            rendering=rendering,
            served=served,
        )
        if served is not None:
            # A GPU the caller's fingerprint or config names is not drawn from them.
            pro.check_served(config.get('webGl:renderer'), served)

    # ---- browser behaviour ------------------------------------------------
    config.setdefault('allowAddonNewtab', bool(allow_addon_new_tab))
    if instant_animations:
        LeakWarning.warn(WARNINGS_DATA['instant_animations'], i_know_what_im_doing)
        config['instantAnimations'] = True
    if show_cursor:
        config['showcursor'] = True
    config.update(proxy_credentials)

    # ---- switches ----------------------------------------------------------
    if block_images:
        LeakWarning.warn(WARNINGS_DATA['block_images'], i_know_what_im_doing)
        args.append('--blink-settings=imagesEnabled=false')
    # A proxied context's WebRTC already leaves through the proxy (patch 0031);
    # this keeps it to TCP through the proxy, with no UDP at all.
    if block_webrtc:
        args.append(WEBRTC_BLOCK_SWITCH)
    if block_webgl:
        LeakWarning.warn(WARNINGS_DATA['block_webgl'], i_know_what_im_doing)
        args.extend(['--disable-webgl', '--disable-webgl2'])
    if enable_cache is False:
        args.append('--disk-cache-size=1')

    add_default_addons(addons, exclude_addons)
    if addons:
        confirm_paths(addons)
        args.append('--load-extension=' + ','.join(abspath(path) for path in addons))
    # A repeated --disable-features replaces Playwright's own list (Chromium
    # reads the last one): only the launcher's own features are disabled, so
    # Playwright's defaults (ThirdPartyStoragePartitioning, ...) stay on as in
    # stock Chrome.
    disabled = [*LAUNCHER_DISABLED_FEATURES]
    if disable_coop:
        LeakWarning.warn(WARNINGS_DATA['disable_coop'], i_know_what_im_doing)
        disabled.append('CrossOriginOpenerPolicy')
    if debug:
        args.append('--enable-logging=stderr')
    if addons:
        # Chrome 137+ ignores --load-extension unless this feature is off.
        disabled.append('DisableLoadExtensionCommandLineSwitch')
    args.append('--disable-features=' + ','.join(disabled))

    audit = audit_switches(args, strict=not i_know_what_im_doing)
    launch_args = audit.args
    if debug:
        for arg, reason in audit.dropped:
            print(f'[camouwolf] dropped {arg}: {reason}')

    # The switches the audit refuses from a caller are the ones the launcher
    # derives from the identity, so the window, the UI language and the
    # Accept-Language header cannot disagree with it.
    # Chrome rounds the window through device pixels, so the switches carry the
    # input it reads back as the claimed window.
    dpr = float(config.get('window.devicePixelRatio') or 1)
    outer_width, outer_height = config.get('window.outerWidth'), config.get('window.outerHeight')
    screen_x, screen_y = config.get('window.screenX'), config.get('window.screenY')
    if outer_width and outer_height:
        (x, width), (y, height) = (
            window_switch_bounds(int(screen_x or 0), int(outer_width), dpr),
            window_switch_bounds(int(screen_y or 0), int(outer_height), dpr),
        )
        launch_args.append(f'--window-size={width},{height}')
        if screen_x is not None and screen_y is not None:
            launch_args.append(f'--window-position={x},{y}')
    elif screen_x is not None and screen_y is not None:
        launch_args.append(f'--window-position={int(screen_x)},{int(screen_y)}')
    if headless is True and (info := headless_screen_info(config)):
        launch_args.append(info)
    if languages:
        launch_args.append(f'--lang={languages[0]}')
        launch_args.append(f'--accept-lang={",".join(languages)}')
        if OS_NAME == 'lin':
            # Chromium on Linux takes its UI locale from the environment.
            env['LANGUAGE'] = languages[0].replace('-', '_')
    launch_args = merge_list_switches(launch_args)

    # ---- chromium_prefs ----------------------------------------------------
    if chromium_prefs:
        user_data_dir = launch_options.get('user_data_dir')
        if not user_data_dir:
            raise ValueError(
                'chromium_prefs are written to the profile, so they need a persistent context: pass '
                'persistent_context=True and user_data_dir=. For a non-persistent launch, use `args` '
                '(command-line switches) instead.'
            )
        write_chromium_prefs(user_data_dir, chromium_prefs)

    # ---- environment -------------------------------------------------------
    if owned_display:
        dpr = float(config.get('window.devicePixelRatio') or 1)
        width = config.get('screen.width') or config.get('window.outerWidth')
        height = config.get('screen.height') or config.get('window.outerHeight')
        if width and height:
            owned_display.fit(math.ceil(width * dpr), math.ceil(height * dpr))
        env['DISPLAY'] = owned_display.get()
    if debug:
        print('[DEBUG] Config:')
        pprint(masked_config(config))
    # A passthrough launch keeps the host's fonts and timezone: only the
    # behaviour keys go to the browser.
    env.update(config_env_vars(config) if passthrough else get_env_vars(config, target_os, path=browser_binary))

    ignored = launch_options.pop('ignore_default_args', None)
    if ignored is True:
        ignore_default_args: Any = True
    else:
        ignore_default_args = list(dict.fromkeys([
            *IGNORED_DEFAULT_ARGS, *(PLAYWRIGHT_HEADLESS_ARGS if headless is True else ()),
            *((SOFTWARE_WEBGL_SWITCH,) if passthrough else ()), *(ignored or [])
        ]))

    if telemetry is False:
        # The opt-out travels with the options, so NewBrowser(from_options=...) keeps it.
        env[TELEMETRY_ENV] = '0'

    if pro_build:
        # Last, so nothing that can still fail runs while the lease is held.
        env.update(pro.take_lease(pro_build, config))

    return {
        'executable_path': browser_binary,
        'args': launch_args,
        'env': env,
        'headless': headless,
        'ignore_default_args': ignore_default_args,
        **({'proxy': browser_proxy} if browser_proxy else {}),
        **launch_options,
    }
