import ctypes.util
import json
import logging
import re
import os
from urllib.parse import urlsplit
import platform
import shutil
import threading
from functools import wraps
from inspect import Parameter, signature
from os import environ
from os.path import abspath
from pathlib import Path
from pprint import pprint
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Tuple, Union

import numpy as np
from camoucore.compact_json import dumps
from camoucore.display import has_display, largest_display
from camoucore.geolocation import ALLOW_GEOIP, geoip_allowed, get_geolocation
from camoucore.ip import ExitGeo, Proxy, public_ip, valid_ipv4, valid_ipv6
from camoucore.locales import SELECTOR, handle_locales
from camoucore.virtdisplay import SCREEN_KEY, VirtualDisplay
from platformdirs import user_cache_dir
from ua_parser import user_agent_parser

from camoucore.passthrough import check_passthrough, warn_passthrough

from . import driver_defaults
from .defaults import with_defaults
from .addons import DefaultAddons, add_default_addons, confirm_paths
from .display_profile import DisplayProfileOption, apply_display_profile
from .exceptions import (
    InvalidOS,
    InvalidPropertyType,
    UnknownProperty,
    NonFirefoxFingerprint,
    UnknownIPLocation,
)
from .fingerprints import Screen, platform_to_os, from_fpgen, from_preset, generate_fingerprint, get_random_preset, _generate_random_font_subset, draw_voice_config, fix_navigator_arch, fix_hardware_concurrency, set_cpu_default, identity_salt, drop_audio_seed, identity_seed, follow_baseline_protection, clamp_screen_to_display, clamp_window_dimensions, clamp_window_position, raise_screen_to_modern_floor, set_media_devices_defaults, WINDOWS_11_MARKER_FONTS, OS_KEYS, OS_NAMES
from . import coherence, host_machine, pro
from .humanize import HumanizeSetting, normalize as normalize_humanize
from .ip import proxy_auth_env, proxy_auth_init_script, public_ipv6, socks5_auth
from .managed import Managed, managed_request
from .proxy_session import ProxySession
import warnings

from camoucore.launcher.identity_os import refuse_other_os, standard_identity_os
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

from .product import PRODUCT
from .pkgman import (
    INSTALL_DIR,
    LAUNCHER_CONSTANTS,
    LOCAL_DATA,
    OS_NAME,
    Version,
    build_file,
    effective_version_min,
    ensure_browser_profile_dir,
    get_path,
    installed_verstr,
    launch_path,
    selected_launch_path,
    warn_if_package_outdated,
)
from .gpudisplay import GPU_PREFS, GpuDisplay, enumerate_gpus, headless_render_node, select_gpu
from ._warnings import WARNINGS_DATA, FallbackWarning, LeakWarning, _warn_from_caller
from .host_rendering import Gpu, add_canvas_placeholder, has_canvas_placeholder, set_webgpu
from .webgl import firefox_gpus, sample_webgl_for_screen, webgl_for_gpu


# Xvfb geometry for a passthrough launch on headless='virtual' (start_virtual_display).
PASSTHROUGH_SCREEN = '1920x1080x24'

# Camoucat preferences to cache previous pages and requests
CACHE_PREFS: Dict[str, Any] = LAUNCHER_CONSTANTS['cachePrefs']

# Behind a SOCKS5 proxy with proxy_dns='doh': names are resolved by DoH alone,
# at the resolver Firefox's own DoH rollout uses (docs/proxy-dns.md).
PROXY_DOH_PREFS: Dict[str, Any] = LAUNCHER_CONSTANTS['proxyDohPrefs']

# Prefs whose default differs between Firefox's Windows and Linux builds (all.js,
# firefox.js and StaticPrefList.yaml, checked on 158) and that a page or the
# user can observe, set to the Windows default:
#   - eat_space_to_next_word: double-click selects the trailing space too.
#   - general.autoScroll, middlemouse.*: middle click autoscrolls. Linux instead pastes the
#     X11 primary selection, firing a paste event no Windows browser sends.
#   - full-screen-api.transition-duration.*: GTK builds have no transition.
#   - ui.scrollToClick, slider.snapMultiplier, click_and_hold_track: a track
#     click pages rather than jumps (GTK otherwise reads the desktop setting),
#     a thumb dragged far off snaps back, and holding on the track stops at
#     the pointer.
# Windows-only machinery (DirectComposition, ClearType, WMF) does nothing in a
# Linux build and is left out, as is media.eme.enabled: Windows has PlayReady
# behind EME, which a Linux build cannot supply.
WINDOWS_BEHAVIOUR_PREFS: Dict[str, Any] = LAUNCHER_CONSTANTS['windowsBehaviourPrefs']

# The look-and-feel prefs a headless Linux identity reads (launch_options).
HEADLESS_DESKTOP: Dict[str, Any] = json.loads((LOCAL_DATA / 'headless-desktop.json').read_bytes())


def _physical_scale(config: Dict[str, Any], prefs: Optional[Dict[str, Any]] = None) -> float:
    """Monitor pixels per CSS pixel of the window at the scale it renders at.

    Linux reports the monitor in pixels at scale 1. On Windows and macOS the
    host's own scaling is already in the bounds and is not known here, so 1.
    """
    if OS_NAME != 'lin':
        return 1.0
    pref = float((prefs or {}).get('layout.css.devPixelsPerPx') or -1)  # -1 is Firefox's "the system's"
    return pref if pref > 0 else float(config.get('window.devicePixelRatio') or 1)


def _host_os_key() -> Optional[str]:
    """The host OS in fonts.json / target_os terms ('mac', 'win', 'lin')."""
    return {'Darwin': 'mac', 'Windows': 'win', 'Linux': 'lin'}.get(platform.system())


# navigator.storage.estimate().quota is not a constant: Gecko derives it from
# the disk. GetTemporaryStorageLimit() (dom/quota/ActorsParent.cpp) takes
# nsIFile::GetDiskCapacity() of the storage directory and halves it, then
# QuotaManager::GetGroupLimitForLimit() reports min(that / 5, 10 GiB) to the
# page -- so any disk of 100 GB or more reads back as exactly 10 GiB, and a
# smaller one as its own capacity / 10.
_QUOTA_FIXED_LIMIT_PREF = 'dom.quotaManager.temporaryStorage.fixedLimit'
# The pref is a signed 32-bit int in KB. Any value above 50 GiB already reports
# the 10 GiB group cap, so clamping a multi-terabyte disk changes nothing a page
# can see.
_INT32_MAX = 2**31 - 1


def _stock_profile_disk_capacity_kb() -> Optional[int]:
    """Half the capacity of the disk a stock Firefox profile would live on, in KB.

    That is the number Gecko's own GetTemporaryStorageLimit() would compute on
    this machine, and it is what `dom.quotaManager.temporaryStorage.fixedLimit`
    takes. Capacity is always a multiple of the filesystem block size, so the
    KB conversion is exact rather than a rounding of it.

    The disk a stock profile lives on, not the one Playwright's throwaway
    profile lands on: on a host whose temp directory is a tmpfs, that profile
    sits on a RAM-sized volume no real Firefox profile would (measured here:
    3 189 253 734 from a 29.7 GiB /tmp, where the same machine's own Firefox
    reports 10 737 418 240).
    """
    home = Path.home()
    if OS_NAME == 'win':
        appdata = os.environ.get('APPDATA')
        candidates = [Path(appdata) / 'Mozilla' if appdata else home, home]
    elif OS_NAME == 'mac':
        candidates = [home / 'Library' / 'Application Support' / 'Firefox', home]
    else:
        candidates = [home / '.mozilla', home]

    for candidate in candidates:
        # The directory only exists if Firefox has ever run here; walk up to
        # the first path that does, which is on the same filesystem anyway.
        probe = candidate
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        try:
            total = shutil.disk_usage(probe).total
        except OSError:
            continue
        if total > 0:
            return min(total // 2 // 1024, _INT32_MAX)
    return None


def _generate_fontconfig(
    fontconfig_path: str, path: Optional[Path] = None, os_dir: Optional[str] = None
) -> str:
    """
    Generates a runtime fontconfig that resolves bundled font paths absolutely.
    The bundled fonts.conf uses prefix="cwd" relative paths which break when
    Playwright's working directory differs from the browser install directory.
    Writes a patched copy to the platform cache dir (deterministic, only
    regenerated when content changes). This must not live inside the versioned
    browser bundle: the bundle is commonly baked into an image as root and run
    as a non-root user, so it is read-only at launch time.
    """
    import hashlib

    # Beside the caller's own binary when they supplied one; see get_env_vars.
    fonts_dir = str(path.parent / "fonts") if path else get_path("fonts")

    # Which directories this identity's OS may see.
    #
    # fontconfig scans <dir> RECURSIVELY, so the parent must never be named: it
    # would make every other OS's files reachable by the renderer -- hidden by
    # the allowlist for direct lookups, but still candidates for glyph fallback
    # (an emoji or CJK glyph from Segoe UI Emoji / PingFang on a machine
    # claiming Linux).
    #
    # The bundle stores each face ONCE, in a directory named for the set of
    # OSes that use it (L, M, W, LM, LW, MW, LMW) -- see browser/bundle/fonts/groups.json
    # and docs/FONTS.md in daijro/camoucat. Storing per-OS instead meant 41% of the
    # bundle was byte-identical copies. An OS reads the four groups its letter
    # appears in, so nothing has to be hidden after the fact: a face Windows
    # must not see is simply not in a group Windows reads.
    scan_dirs = []
    groups_path = os.path.join(fonts_dir, "groups.json")
    os_key = OS_KEYS.get(os_dir or '')
    if os_key and os.path.exists(groups_path):
        try:
            with open(groups_path, 'rb') as fh:
                read_by = json.loads(fh.read()).get('readBy', {}).get(os_key, [])
            scan_dirs = [
                os.path.join(fonts_dir, g)
                for g in read_by
                if os.path.isdir(os.path.join(fonts_dir, g))
            ]
        except (OSError, ValueError):
            scan_dirs = []
    if not scan_dirs:
        # Older bundles ship fonts/<os>/ with each OS's set duplicated in full.
        if os_dir and os.path.isdir(os.path.join(fonts_dir, os_dir)):
            scan_dirs = [os.path.join(fonts_dir, os_dir)]
        else:
            scan_dirs = [fonts_dir]

    fonts_conf_src = os.path.join(fontconfig_path, "fonts.conf")

    with open(fonts_conf_src, 'r') as f:
        conf_content = f.read()

    conf_content = conf_content.replace(
        '<dir prefix="cwd">fonts</dir>',
        "\n\t".join(f'<dir>{d}</dir>' for d in scan_dirs),
    )

    # INSTALL_DIR is Product.cache_dir; see pkgman.
    cache_dir = str(INSTALL_DIR / 'fontconfig')
    os.makedirs(cache_dir, exist_ok=True)

    content_hash = hashlib.sha256(conf_content.encode()).hexdigest()[:12]
    runtime_conf = os.path.join(cache_dir, f'fonts-{content_hash}.conf')
    if not os.path.exists(runtime_conf):
        with open(runtime_conf, 'w') as f:
            f.write(conf_content)

    return runtime_conf


def warn_if_executable_predates_playwright(path: Optional[Path]) -> None:
    """Warn when a caller's own binary is older than their Playwright needs.

    A managed install below the floor is simply upgraded (pkgman resolves it),
    but `executable_path` deliberately bypasses that -- the caller supplied the
    binary, so we neither replace it nor download another. That leaves the one
    pairing nothing checks: an old build driven by Playwright >= 1.61, which
    sends viewport fields the older Juggler schema rejects.

    This warns rather than raises, because the pairing is not always fatal.
    Camoucat defaults to no_viewport when it spoofs window dimensions
    (sync_api), and Playwright then never sends Browser.setDefaultViewport --
    so the default path works on an old build. It breaks only when a viewport
    is set explicitly, and then the error is a bare "Protocol error
    (Browser.setDefaultViewport)" with nothing pointing at the real cause.
    Refusing to launch would break setups that currently work.

    A build with no version.json beside it -- an unpackaged objdir build, say --
    tells us nothing, so it is left alone.
    """
    if path is None:
        return
    try:
        installed = Version.from_path(Path(path).parent)
    except (FileNotFoundError, KeyError, ValueError):
        return

    required = effective_version_min()
    if installed >= required:
        return

    warnings.warn(
        f"The Camoucat build at {path} is {installed.build}, but Playwright "
        f"{_resolved_playwright_version_str()} needs at least {required.build}. "
        "Contexts created with an explicit viewport will fail with "
        '"Protocol error (Browser.setDefaultViewport)". Update the build, or pin '
        "playwright<1.61.",
        RuntimeWarning,
        stacklevel=3,
    )


def _resolved_playwright_version_str() -> str:
    from importlib.metadata import version

    try:
        return version('playwright')
    except Exception:
        return 'the installed version'


def get_pref_env_vars(prefs: Dict[str, Any]) -> Dict[str, str]:
    """
    Pass the launcher's Firefox prefs to browser/settings/camoucat.cfg, which applies them
    at STARTUP (CAMOU_PREFS_1..N, chunked like CAMOU_CONFIG).

    Playwright's non-persistent launch writes no user.js: firefox_user_prefs only
    reach the browser at runtime, through juggler's Browser.enable, after startup.
    Anything Gecko reads during startup therefore raced or never applied -- e.g.
    intl.locale.requested lost the race against the parent's pre-created
    dom.properties string bundles on Windows (fr-FR validation messages English
    in 3 of 4 launches), and mirror-once prefs such as
    gfx.bundled-fonts.activate were ignored outright.
    """
    if not prefs:
        return {}
    # ASCII only: on Windows autoconfig's getenv() reads the environment through
    # the ANSI code page, which would mangle a raw UTF-8 pref value (\u escapes
    # survive it and JSON.parse restores them).
    data = json.dumps(prefs, ensure_ascii=True, separators=(',', ':'))
    chunk_size = 2047 if OS_NAME == 'win' else 32767
    return {
        f"CAMOU_PREFS_{(i // chunk_size) + 1}": data[i : i + chunk_size]
        for i in range(0, len(data), chunk_size)
    }


def get_env_vars(
    config_map: Dict[str, str],
    user_agent_os: str,
    path: Optional[Path] = None,
    fontconfig: bool = True,
) -> Dict[str, Union[str, float, bool]]:
    """
    Gets a dictionary of environment variables for Camoucat.

    `path` is the caller's own executable, when they supplied one. The bundled
    fontconfig is read from beside that binary rather than from the managed
    install, the same way _load_properties() already treats properties.json:
    a caller running their own build should not be resolved against, or made
    to download, a different one. `fontconfig=False` leaves the host's own
    fontconfig, for a passthrough launch.
    """
    env_vars: Dict[str, Union[str, float, bool]] = {}
    try:
        config_str = dumps(config_map)
    except (TypeError, ValueError) as e:
        raise InvalidPropertyType(f"The config cannot be serialized to JSON: {e}") from e

    # Split the config into chunks
    chunk_size = 2047 if OS_NAME == 'win' else 32767
    for i in range(0, len(config_str), chunk_size):
        env_vars[f"CAMOU_CONFIG_{(i // chunk_size) + 1}"] = config_str[i : i + chunk_size]

    if OS_NAME == 'lin' and fontconfig:
        # https://github.com/coryking/camoufox/commit/f21eeb2850a74cc104fb57e17e0a2fa27b7a2a28
        # Thanks @coryking
        # The fontconfig directories are named for the OS ('linux'), not its key ('lin').
        os_dir = OS_NAMES.get(user_agent_os, user_agent_os)

        # v150+ uses "fontconfig/"; older bundles shipped "fontconfigs/".
        def _bundle_path(*parts: str) -> str:
            if path:
                return str(path.parent.joinpath(*parts))
            return get_path(os.path.join(*parts))

        fontconfig_path = _bundle_path("fontconfig", os_dir)
        if not os.path.exists(os.path.join(fontconfig_path, "fonts.conf")):
            fontconfig_path = _bundle_path("fontconfigs", os_dir)

        if not os.path.exists(os.path.join(fontconfig_path, "fonts.conf")):
            raise FileNotFoundError(
                f"fonts.conf not found in {fontconfig_path}; the Camoucat bundle is incomplete."
            )

        env_vars['FONTCONFIG_FILE'] = _generate_fontconfig(fontconfig_path, path=path, os_dir=os_dir)

    return env_vars


def _load_properties(path: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    """
    Loads the properties.json file: property -> its entry. An entry with a
    "removed" field is a key the browser no longer reads; it stays declared so
    that older libraries, which reject undeclared keys, still launch.
    """
    prop_file = build_file(path, "properties.json") if path else get_path("properties.json")
    with open(prop_file, "rb") as f:
        prop_dict = json.loads(f.read())

    return {prop['property']: prop for prop in prop_dict}


def strict_config() -> bool:
    """True when CAMOUCAT_STRICT_CONFIG asks validate_config to reject unknown keys."""
    return (PRODUCT.getenv('STRICT_CONFIG') or '').strip().lower() not in ('', '0', 'false', 'no')


def validate_config(config_map: Dict[str, Any], path: Optional[Path] = None) -> None:
    """
    Validates the config map against the build's properties.json, and lifts a
    numeric value below its declared `min` up to it.

    A key the build does not declare is reported and skipped, so a newer library
    still launches an older build. With CAMOUCAT_STRICT_CONFIG=1 it raises
    UnknownProperty instead: CI sets it against the newest release, so the
    launcher cannot ship a writer for a key no released browser reads.
    """
    properties = _load_properties(path=path)
    strict = strict_config()

    for key, value in config_map.items():
        entry = properties.get(key)
        if not entry:
            if strict:
                raise UnknownProperty(
                    f"Unknown property '{key}': this Camoucat build reads no such config key "
                    f"({PRODUCT.env_var('STRICT_CONFIG')} is set)."
                )
            if key == 'voices:speechd':
                LeakWarning.warn(WARNINGS_DATA['voices_unread'])
            print(f'Skipping unknown patch {key} : {value}')
            continue  # Not supported by this browser version: reported, then skipped
        if 'removed' in entry:
            print(f'Skipping {key}: removed in {entry["removed"]}, it has no effect')
            continue
        expected_type = entry['type']
        if not validate_type(value, expected_type):
            raise InvalidPropertyType(
                f"Invalid type for property {key}. Expected {expected_type}, got {type(value).__name__}"
            )

        if 'min' in entry and value < entry['min']:
            config_map[key] = entry['min']

        if key == 'timezone':
            validate_timezone(value)
        if key == 'voices':
            validate_voices(value)
        if key == 'voices:speechd':
            validate_speechd_voices(value)


def apply_launch_rules(
    target_os: str,
    config: Dict[str, Any],
    firefox_user_prefs: Dict[str, Any],
    user_pref_keys: set,
    env: Dict[str, Union[str, float, bool]],
    path: Optional[Path] = None,
) -> None:
    """
    Applies the prefs and environment variables the build declares in its
    launch.json. A build that needs a pref or variable set at launch for a
    feature it compiles in says so there, so the launcher needs no knowledge of
    any particular build. Most builds ship no launch.json.

    Each rule may restrict itself to identity OSes (`target`) and host OSes
    (`host`), both in 'win'/'mac'/'lin' terms. `env` sets variables verbatim,
    `envPaths` to a file relative to the build's directory, which must exist,
    `envPathsOptional` likewise but only when the file exists, and
    `envFromConfig` to the value of a config key when the identity has one.
    `config` sets config keys. `fontAliases` adds, for each family the font
    list has, the names a page can also ask that OS for ({"Arial": ["Arial
    Black"]}): the list blocks a name it lacks. It is a list of {`add`, `with`},
    where `with`, if given, names families of which the list must have one.
    `ldPreload` appends each build-relative
    library that exists to LD_PRELOAD (appended, never replacing one the
    caller has), and `envCacheDirs` points each variable at a per-user cache
    directory of that name, created on demand. A pref the caller set, a config
    key the identity has, or a variable already in the environment, is never
    replaced.

    An `exclusive` rule owns its variables: where it does not apply they are
    removed from the environment, the caller's included, so a feature meant for
    one target/host pairing cannot leak into another through an inherited
    variable. A rule's `warn` is emitted as a RuntimeWarning when it applies.
    """
    launch_file = str(build_file(path, "launch.json") if path else get_path("launch.json"))
    if not os.path.exists(launch_file):
        return
    with open(launch_file, "rb") as f:
        rules = json.loads(f.read()).get('rules', [])

    host_os = _host_os_key()

    def applies(rule: Dict[str, Any]) -> bool:
        return target_os in rule.get('target', [target_os]) and host_os in rule.get(
            'host', [host_os]
        )

    def owned(rule: Dict[str, Any]) -> set:
        return {
            key
            for field in ('env', 'envPaths', 'envPathsOptional', 'envFromConfig', 'envCacheDirs')
            for key in rule.get(field, {})
        }

    matched = [rule for rule in rules if applies(rule)]
    claimed = set().union(*(owned(rule) for rule in matched))
    for rule in rules:
        if rule.get('exclusive') and not applies(rule):
            for key in owned(rule) - claimed:
                env.pop(key, None)

    for rule in matched:
        if rule.get('warn'):
            warnings.warn(str(rule['warn']), RuntimeWarning, stacklevel=3)
        for key, value in rule.get('prefs', {}).items():
            if key not in user_pref_keys:
                firefox_user_prefs[key] = value
        for key, value in rule.get('env', {}).items():
            env.setdefault(key, value)
        for key, relative in rule.get('envPaths', {}).items():
            if key in env:
                continue
            resolved = os.path.normpath(os.path.join(os.path.dirname(launch_file), relative))
            if not os.path.exists(resolved):
                raise FileNotFoundError(
                    f"{launch_file} needs {resolved} for {key}, and it does not exist."
                )
            env[key] = resolved
        for key, relative in rule.get('envPathsOptional', {}).items():
            resolved = os.path.normpath(os.path.join(os.path.dirname(launch_file), relative))
            if key not in env and os.path.exists(resolved):
                env[key] = resolved
        for key, value in rule.get('config', {}).items():
            config.setdefault(key, value)
        for aliases in rule.get('fontAliases', []):
            fonts = config.get('fonts') or []
            if 'with' in aliases and not set(aliases['with']) & set(fonts):
                continue
            added = [name for family, names in aliases['add'].items() if family in fonts for name in names]
            if added:
                config['fonts'] = list(dict.fromkeys([*fonts, *added]))
        # `env` is the caller's environment (a copy of os.environ by default)
        # and is spread last into the launch environment, so appending here is
        # what keeps an LD_PRELOAD someone already has.
        for relative in rule.get('ldPreload', []):
            resolved = os.path.normpath(os.path.join(os.path.dirname(launch_file), relative))
            preload = str(env.get('LD_PRELOAD') or '')
            if os.path.exists(resolved) and resolved not in preload.split(':'):
                env['LD_PRELOAD'] = f'{preload}:{resolved}' if preload else resolved
        for key, name in rule.get('envCacheDirs', {}).items():
            if key not in env:
                cache_dir = user_cache_dir(f'{PRODUCT.name}-{name}')
                os.makedirs(cache_dir, exist_ok=True)
                env[key] = cache_dir
        for key, config_key in rule.get('envFromConfig', {}).items():
            if config_key in config:
                env.setdefault(key, str(config[config_key]))


def validate_type(value: Any, expected_type: str) -> bool:
    """
    Validates the type of the value.
    """
    if expected_type == "str":
        return isinstance(value, str)
    elif expected_type == "int":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    elif expected_type == "uint":
        return (
            isinstance(value, int) or (isinstance(value, float) and value.is_integer())
        ) and value >= 0
    elif expected_type == "double":
        return isinstance(value, (float, int))
    elif expected_type == "bool":
        return isinstance(value, bool)
    elif expected_type == "array":
        return isinstance(value, list)
    elif expected_type == "dict":
        return isinstance(value, dict)
    else:
        return False


# The five fields MaskConfig::MVoices() requires of every `voices` entry. It
# skips anything missing one of them, so a bare "Name:lang:type" string or a
# half-filled object registers nothing -- and a voice list that registers
# nothing leaves the host's native voices exposed. Reject the bad shape here,
# before launch, instead of letting it degrade silently in the browser (#731).
VOICE_FIELDS: Tuple[str, ...] = ('lang', 'name', 'voiceUri', 'isDefault', 'isLocalService')


def validate_voices(voices: Any) -> None:
    """
    Validates that every `voices` entry is a complete voice object.
    """
    if not isinstance(voices, list):
        raise InvalidPropertyType(
            f"Invalid type for property voices. Expected array, got {type(voices).__name__}"
        )

    for index, voice in enumerate(voices):
        if not isinstance(voice, dict):
            raise InvalidPropertyType(
                f"Invalid voices[{index}]: expected an object with "
                f"{{{', '.join(VOICE_FIELDS)}}}, got {type(voice).__name__} "
                f"({voice!r}). Camoucat needs full voice objects, not names."
            )
        missing = [field for field in VOICE_FIELDS if field not in voice]
        if missing:
            raise InvalidPropertyType(
                f"Invalid voices[{index}]: missing {', '.join(missing)}. "
                f"Every voice needs {{{', '.join(VOICE_FIELDS)}}}."
            )


def validate_speechd_voices(grid: Any) -> None:
    """
    Validates a `voices:speechd` grid: {"languages": [[name, lang], ...],
    "variants": [name, ...]}, the shape MaskConfig::MSpeechdVoices() expands.
    """
    languages = grid.get('languages') if isinstance(grid, dict) else None
    variants = grid.get('variants') if isinstance(grid, dict) else None
    if not (
        isinstance(languages, list)
        and all(
            isinstance(entry, list) and len(entry) == 2 and all(isinstance(x, str) for x in entry)
            for entry in languages
        )
        and isinstance(variants, list)
        and all(isinstance(v, str) for v in variants)
    ):
        raise InvalidPropertyType(
            'Invalid voices:speechd: expected {"languages": [[name, lang], ...], "variants": [name, ...]}'
        )


def get_target_os(config: Dict[str, Any]) -> Literal['mac', 'win', 'lin']:
    """
    Gets the OS from the config if the user agent is set,
    otherwise returns the OS of the current system.
    """
    if config.get("navigator.userAgent"):
        return determine_ua_os(config["navigator.userAgent"])
    return OS_NAME


def determine_ua_os(user_agent: str) -> Literal['mac', 'win', 'lin']:
    """
    Determines the OS from the user agent string.
    """
    parsed_ua = user_agent_parser.ParseOS(user_agent).get('family')
    if not parsed_ua:
        raise ValueError("Could not determine OS from user agent")
    if parsed_ua.startswith("Mac"):
        return "mac"
    if parsed_ua.startswith("Windows"):
        return "win"
    return "lin"


def get_screen_cons(headless: Optional[bool] = None) -> Optional[Screen]:
    """
    Determines a sane viewport size for Camoucat if being ran in headful mode.

    Bounds are CSS pixels, the unit Firefox lays its windows out in -- see
    camoucore.display for why that differs from the monitor's physical size.
    """
    if headless is True:
        return None  # Skip if headless
    display = largest_display()
    if display is None:
        return None  # Skip if the display can't be probed
    return Screen(max_width=display.width, max_height=display.height)


def update_fonts(config: Dict[str, Any], target_os: str) -> None:
    """
    Updates the fonts for the target OS.
    """
    with open(os.path.join(os.path.dirname(__file__), "fonts.json"), "rb") as f:
        fonts = json.loads(f.read())[target_os]

    # Merge with existing fonts
    if 'fonts' in config:
        config['fonts'] = np.unique(fonts + config['fonts']).tolist()
    else:
        config['fonts'] = fonts


def check_custom_fingerprint(fingerprint: Dict[str, Any]) -> None:
    """
    Asserts that the passed fingerprint is a valid Firefox fingerprint,
    and warns the user that passing their own fingerprint is not recommended.
    """
    # Check what the browser is
    user_agent = (fingerprint.get('navigator') or {}).get('userAgent') or ''
    browser_name = user_agent_parser.ParseUserAgent(user_agent).get('family', 'Non-Firefox')
    if browser_name != 'Firefox':
        raise NonFirefoxFingerprint(
            f'"{browser_name}" fingerprints are not supported in Camoucat. '
            'Using fingerprints from a browser other than Firefox WILL lead to detection. '
            'If this is intentional, pass `i_know_what_im_doing=True`.'
        )

    LeakWarning.warn(WARNINGS_DATA['custom_fingerprint'], False)


def cpu_identity_pref(config: Dict[str, Any]) -> int:
    """general.cpu_identity for the identity's CPU: 0 compute as the host, 1
    Intel x86, 2 AMD x86, 3 ARM64 (every ARM64 CPU computes alike)."""
    arch, maker = config.get('cpu:arch'), config.get('cpu:manufacturer')
    table = LAUNCHER_CONSTANTS['cpuIdentityPref']
    if arch == 'arm':
        return table['arm']
    return table.get(f'x86/{maker}', 0) if arch in ('x86', None) else 0


def vpx_realtime_only(config: Dict[str, Any], target_os: str) -> bool:
    """media.libvpx.realtime_only: Firefox builds libvpx realtime-only for
    Windows and Linux on ARM64 (not macOS), which changes the WebCodecs VP8/VP9
    encoders' output and rejects quality-mode VP8 outright."""
    return config.get('cpu:arch') == 'arm' and target_os in ('win', 'lin')


_CPU_OS_NAMES = {'windows': 'win', 'macos': 'mac', 'linux': 'lin'}


def _os_for_cpu(cpu: Any, os: Optional[ListOrString]) -> ListOrString:
    """The OSes a machine with this CPU can run, among those asked for.

    Raises ValueError when the CPU is malformed or none of them can. With no
    OS asked for, only OSes with a GPU fpgen recorded beside such a CPU are
    drawn: an ARM identity is a Mac, or Linux rendering with llvmpipe, until
    Windows-on-ARM or Linux-on-ARM GPUs are recorded.
    """
    asked = [os] if isinstance(os, str) else list(os or _CPU_OS_NAMES)
    check_valid_os(asked)
    errors, fits = [], []
    for name in asked:
        try:
            resolved = coherence.resolve_cpu(cpu, _CPU_OS_NAMES[name])
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if os is None and not any(
            coherence.gpu_fits_cpu(r, _CPU_OS_NAMES[name], resolved.get('cpu:arch'), resolved.get('cpu:manufacturer'))
            for _, r in firefox_gpus(_CPU_OS_NAMES[name])
        ):
            errors.append(f'fpgen has recorded no {name} GPU beside that CPU')
            continue
        fits.append(name)
    if not fits:
        raise ValueError(f'cpu={cpu!r}: ' + '; '.join(dict.fromkeys(errors)))
    return fits[0] if len(fits) == 1 else fits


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
    # Assert that the OS is supported by Camoucat
    if os not in ('windows', 'macos', 'linux'):
        raise InvalidOS(f"Camoucat does not support the OS: '{os}'")


def set_into(target: Dict[str, Any], key: str, value: Any) -> None:
    """
    Sets a new key/value into the target dictionary.
    Given that the key does not exist in the target dictionary.
    """
    if key not in target:
        target[key] = value


def socks5_host(proxy: Optional[Dict[str, Any]]) -> Optional[str]:
    """The host of a SOCKS5 proxy, or None when `proxy` is not one."""
    if not proxy:
        return None
    url = urlsplit(str(proxy.get('server', '')))
    return url.hostname if url.scheme.lower() == 'socks5' else None


def proxy_carries_no_udp(server: str) -> bool:
    """Whether a Playwright proxy server is an HTTP(S) proxy (a bare host:port is one), which carries no UDP."""
    scheme = server.split('://', 1)[0].lower() if '://' in server else 'http'
    return scheme in ('http', 'https')


def apply_proxy_dns(
    proxy_dns: Optional[str],
    proxy: Optional[Dict[str, Any]],
    config: Dict[str, Any],
    firefox_user_prefs: Dict[str, Any],
    exit_looked_up: bool,
) -> None:
    """
    Who resolves the names a proxied browser visits (docs/proxy-dns.md).

    'exit', the default: the proxy is given names. 'doh', behind a SOCKS5 proxy
    only: the browser, by DoH through the proxy, as a Firefox at the exit
    resolves its own; it gets HTTPS records, so it sends ECH where that Firefox
    does and starts HTTP/3 on the first connection, and the proxy is given
    addresses. With 'exit' HTTP/3 starts once the origin's Alt-Svc is known.
    'exit' is the default because every SOCKS5 proxy can do it: one that
    refuses the DoH host leaves 'doh' with no resolver, and every page fails.
    HTTP/3 needs a proxy that grants UDP ASSOCIATE, and a Camoucat newer than
    159.0-beta.52. An HTTP proxy is always given names.
    """
    if proxy_dns not in (None, 'doh', 'exit'):
        raise ValueError(f"proxy_dns must be 'doh' or 'exit', not {proxy_dns!r}.")
    host = socks5_host(proxy)
    if host is None:
        if proxy_dns == 'doh':
            raise ValueError("proxy_dns='doh' needs a socks5:// proxy.")
        return
    if proxy_dns != 'doh':
        return
    merge_into(firefox_user_prefs, PROXY_DOH_PREFS)
    # The proxy's own name cannot be asked through the proxy.
    if not (valid_ipv4(host) or valid_ipv6(host)):
        firefox_user_prefs.setdefault('network.trr.excluded-domains', host)
    # The browser picks the address now, so it has to know whether the exit
    # can reach an IPv6 one. Asked only of an exit the launch looks up (geoip).
    if (
        exit_looked_up
        and 'network:ipv4Only' not in config
        and 'webrtc:ipv6' not in config
        and public_ipv6(Proxy(**proxy).as_string()) is None
    ):
        config['network:ipv4Only'] = True


def _keeps_ipv6(
    geo_config: Dict[str, Any], geoip_db: Optional[str], i_know_what_im_doing: bool
) -> bool:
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


def warn_kept_incoherent(violations: List[coherence.Violation]) -> None:
    """
    Warns for each coherence violation the launch left in place because the
    caller set the values involved. Camoucat does not overwrite what the caller
    passed, but an identity no real machine presents is detectable, and a
    caller that records its identities needs to know that it holds one (#956).
    """
    for violation in violations:
        if violation.kept:
            _warn_from_caller(
                WARNINGS_DATA['caller_value_incoherent'].format(keys=', '.join(violation.kept), detail=violation.detail),
                LeakWarning,
            )


def warn_manual_config(config: Dict[str, Any]) -> None:
    """
    Warns the user if they are manually setting properties that Camoucat already sets internally.
    """
    # Manual locale setting
    if is_domain_set(
        config, 'navigator.language', 'headers.Accept-Language', 'locale:'
    ):
        LeakWarning.warn(WARNINGS_DATA['locale'], False)
    # Manual geolocation and timezone setting
    if is_domain_set(config, 'geolocation:', 'timezone'):
        LeakWarning.warn(WARNINGS_DATA['geolocation'], False)
    # Manual User-Agent setting
    if is_domain_set(config, 'headers.User-Agent'):
        LeakWarning.warn(WARNINGS_DATA['header-ua'], False)
    # Manual navigator setting
    if is_domain_set(config, 'navigator.'):
        LeakWarning.warn(WARNINGS_DATA['navigator'], False)
    # Touchscreen digitizer spoofing. Called out separately from the blanket
    # navigator warning because the knock-on effects reach past navigator into
    # CSS pointer media queries and the TouchEvent interfaces.
    if is_domain_set(config, 'navigator.maxTouchPoints'):
        LeakWarning.warn(WARNINGS_DATA['max_touch_points'], False)
    if config.get('instantAnimations'):
        LeakWarning.warn(WARNINGS_DATA['instant_animations'], False)
    # Manual screen/window setting
    if is_domain_set(config, 'screen.', 'window.', 'document.body.'):
        LeakWarning.warn(WARNINGS_DATA['viewport'], False)


def saved_pref(profile_dir: Optional[str], pref: str) -> Any:
    """The value a persistent profile's prefs.js holds for pref, if any."""
    if not profile_dir:
        return None
    try:
        with open(os.path.join(profile_dir, 'prefs.js'), encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return None
    m = re.search(r'user_pref\("' + re.escape(pref) + r'",\s*(.+?)\);', text)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return m.group(1)


def set_toggle_pref(prefs: Dict[str, Any], pref: str, on: bool, stock: Any, toggled: Any,
                    profile_dir: Optional[str]) -> None:
    """Write a toggle only when on, or to clear a persistent non-stock value."""
    if on:
        prefs.setdefault(pref, toggled)
        return
    saved = saved_pref(profile_dir, pref)
    if saved is not None and saved != stock:
        prefs.setdefault(pref, stock)


_WINDOW_DIM_KEYS = (
    'window.outerWidth',
    'window.outerHeight',
    'window.innerWidth',
    'window.innerHeight',
)


def _camou_config_blob(from_options: Dict[str, Any]) -> str:
    env = from_options.get('env') or {}
    chunks = [(int(k.rsplit('_', 1)[1]), v) for k, v in env.items() if k.startswith('CAMOU_CONFIG_')]
    return ''.join(v for _, v in sorted(chunks))


def launch_config(from_options: Dict[str, Any]) -> Dict[str, Any]:
    """The CAMOU_CONFIG these launch options carry."""
    blob = _camou_config_blob(from_options)
    return json.loads(blob) if blob else {}


def launch_os(from_options: Dict[str, Any]) -> str:
    """The OS ('macos', 'windows' or 'linux') of the identity these launch
    options claim, the host's when they claim no user agent."""
    return OS_NAMES[get_target_os(launch_config(from_options))]


def pinned_core_count(from_options: Dict[str, Any]) -> Optional[int]:
    """The core count the browser must be pinned to for these launch options,
    or None: the identity's navigator.hardwareConcurrency when this host can
    honour it (see cpu_affinity), so a page measuring parallelism sees the
    reported number."""
    from camoucore.cpu_affinity import host_cores, supported

    blob = _camou_config_blob(from_options)
    if not blob or not supported():
        return None
    try:
        value = json.loads(blob).get('navigator.hardwareConcurrency')
    except (ValueError, AttributeError):
        return None
    cores = host_cores()
    if isinstance(value, int) and cores and 1 <= value < len(cores):
        return value
    return None


def spoofs_window_dimensions(from_options: Dict[str, Any]) -> bool:
    """
    Whether the CAMOU_CONFIG in a set of launch options spoofs any window
    dimension. The config is chunked across CAMOU_CONFIG_<n> env vars, so
    reassemble it in index order before looking.
    """
    blob = _camou_config_blob(from_options)
    return any(key in blob for key in _WINDOW_DIM_KEYS)


def attach_stock_media_defaults(target: Any) -> Any:
    """Default new_page()/new_context() to the host's own media features.

    Explicit color_scheme= / reduced_motion= / forced_colors= / contrast= from
    the caller always wins; this only replaces Playwright's silent defaults.
    """

    def adjust(kwargs: Dict[str, Any]) -> None:
        for option, value in STOCK_MEDIA_DEFAULTS.items():
            kwargs.setdefault(option, value)

    return _wrap_context_factories(target, adjust)


def attach_desktop_only_warning(target: Any) -> Any:
    """Warn when new_page()/new_context() asks for is_mobile: Camoucat only has
    desktop identities, and Juggler ignores the option (TargetRegistry.js)."""

    def adjust(kwargs: Dict[str, Any]) -> None:
        if kwargs.get('is_mobile'):
            LeakWarning.warn(WARNINGS_DATA['is_mobile'])

    return _wrap_context_factories(target, adjust)


def attach_shared_traffic_warning(target: Any) -> Any:
    """Warn when a browser launched without a proxy gets a context proxy: the
    browser's own traffic (the push connection every context shares) then
    takes the first proxied context's proxy for the browser's life
    (TargetRegistry.getProxyInfo)."""

    def adjust(kwargs: Dict[str, Any]) -> None:
        if kwargs.get('proxy'):
            LeakWarning.warn(WARNINGS_DATA['context_proxy_without_launch_proxy'])

    return _wrap_context_factories(target, adjust)


def attach_no_viewport_default(target: Any) -> Any:
    """
    Default new_page()/new_context() to no_viewport=True.

    Playwright applies a 1280x720 viewport by default, which makes Juggler ask
    the content window to become 1280x720 (TargetRegistry.updateViewportSize).
    When Camoucat is pinning the window to a spoofed size, that request can
    never be satisfied, and awaitViewportDimensions has no timeout -- so the
    second new_page() hangs forever (daijro/camoucat#666).

    With no_viewport, Juggler measures the window instead of resizing it, so the
    handshake resolves immediately and the page reports the spoofed dimensions
    exactly. Explicit viewport=/no_viewport= from the caller always wins.
    """

    def adjust(kwargs: Dict[str, Any]) -> None:
        if 'viewport' not in kwargs and 'no_viewport' not in kwargs:
            kwargs['no_viewport'] = True

    return _wrap_context_factories(target, adjust)


def persistent_context_options(from_options: Dict[str, Any], no_viewport_default: bool) -> Dict[str, Any]:
    """Launch options for launch_persistent_context(). The launch itself creates
    the context, so the defaults new_context() would get go into the options."""
    if no_viewport_default and not ('viewport' in from_options or 'no_viewport' in from_options):
        from_options = {**from_options, 'no_viewport': True}
    return {
        **{k: v for k, v in STOCK_MEDIA_DEFAULTS.items() if k not in from_options},
        **from_options,
    }


def passthrough_context_options(
    preset: Any, os: Any, ff_version: Any, webrtc_ip: Any,
    proxy: Optional[Dict[str, str]], geolocation: Optional[Dict[str, float]], context_kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """NewContext()'s new_context() options on a passthrough browser, whose
    contexts present this machine: no identity, and no exit lookup for a proxy."""
    identity = [name for name, value in (
        ('preset', preset), ('os', os), ('ff_version', ff_version), ('webrtc_ip', webrtc_ip)
    ) if value is not None]
    if identity:
        raise ValueError(
            f'This browser was launched with passthrough=True, so its contexts present this machine: '
            f'pass no {", ".join(identity)}.'
        )
    extra = {name: value for name, value in (('proxy', proxy), ('geolocation', geolocation)) if value is not None}
    return {**context_kwargs, **extra}


def attach_socks5_auth(target: Any) -> Any:
    """
    Let new_context()/new_page() of `target` take a SOCKS5 proxy with a username
    and password.

    Playwright refuses one ("Browser does not support socks5 proxy
    authentication"). The context is made with the proxy alone, and an init
    script hands Juggler the credentials before new_context() returns
    (socks5_auth, proxy_auth_init_script). The wrapper sits on Playwright's
    own Browser object, under both the sync and the async API, where
    new_page() makes its context too.
    """
    impl = getattr(target, '_impl_obj', target)
    original = getattr(impl, 'new_context', None)
    if original is None or getattr(original, '_camoucat_socks5_auth', False):
        return target

    @wraps(original)
    async def new_context(*args: Any, **kwargs: Any) -> Any:
        kwargs['proxy'], auth = socks5_auth(kwargs.get('proxy'))
        context = await original(*args, **kwargs)
        if auth:
            await context.add_init_script(script=proxy_auth_init_script(auth))
        return context

    new_context._camoucat_socks5_auth = True  # type: ignore[attr-defined]
    impl.new_context = new_context
    return target


def attach_context_defaults(browser: Any, no_viewport_default: bool, *, launch_proxy: bool) -> None:
    """Give every new_page()/new_context() of `browser` Camoucat's defaults."""
    attach_socks5_auth(browser)
    if not launch_proxy:
        attach_shared_traffic_warning(browser)
    if no_viewport_default:
        attach_no_viewport_default(browser)
    attach_stock_media_defaults(browser)
    attach_desktop_only_warning(browser)
    driver_defaults.mark(browser)


def plan_rendering(
    target_os: str,
    canvas_noise: Optional[bool],
    named_gpu: Optional[Gpu],
) -> Tuple[bool, bool]:
    """Whether the canvas is covered, and whether the identity's GPU is native.

    The canvas and WebGL render on the host. An identity on the host's OS that
    names no GPU claims none: the browser reports its own GPU and WebGL
    parameters, which match its pixels by construction, and nothing is read
    or written for them (native). Any other identity contradicts the pixels,
    so its canvas is covered unless the caller chose canvas_noise=False; a GPU
    named on the host's OS is not checked against the host's, so it is covered
    too. canvas_noise=True covers every canvas and draws a GPU.
    """
    if canvas_noise:
        return True, False
    if target_os == _host_os_key() and named_gpu is None:
        return False, True
    return canvas_noise is None, False


def host_identity(from_options: Dict[str, Any], canvas_noise: Optional[bool]) -> Optional[str]:
    """For a launch without the canvas placeholder, the OS its contexts must
    claim: the host's, with the browser's own GPU (plan_rendering). Only for
    the default canvas_noise=None; a caller who chose it, or built the options,
    keeps their contexts as they ask."""
    prefs = from_options.get('firefox_user_prefs', {})
    # A farm-rendered browser draws there, not on this host.
    env = from_options.get('env', {})
    if canvas_noise is not None or has_canvas_placeholder(prefs) or pro.RENDER_FILE_ENV in env:
        return None
    # Without the placeholder, the launch claimed the host's OS and no named GPU.
    return _host_os_key()


def mark_launch_os(browser: Any, from_options: Dict[str, Any]) -> None:
    """Record on `browser` the OS it launched as, and whether its contexts may
    claim another: a Pro build, which runs on a lease, renders other OSes."""
    browser._camoucat_launch_os = launch_os(from_options)
    browser._camoucat_any_os = pro.LEASE_FILE_ENV in from_options.get('env', {})


def context_identity(
    browser: Any, os: Optional[str], preset: Optional[Dict[str, Any]], i_know_what_im_doing: Optional[bool] = None
) -> Tuple[Optional[str], bool]:
    """The OS a new context on `browser` claims, and whether it keeps the
    browser's own GPU (no GPU drawn or claimed for it).

    It is the launch's OS unless the caller names another, which a standard
    browser refuses (UnsupportedOSSpoof) as a launch does.

    On a browser without the canvas placeholder they are the host's OS and
    GPU, since the canvas renders there; asking for another OS, or a preset
    that names a GPU, raises.
    """
    marks = vars(browser)
    host_os = marks.get('_camoucat_host_identity')
    launched_as = marks.get('_camoucat_launch_os')
    own_os = OS_NAMES.get(host_os or _host_os_key() or '')
    preset_platform = preset.get('navigator', {}).get('platform', '') if preset else ''
    preset_os = platform_to_os(preset_platform) if preset else None
    asked = [name for name in (os, preset_os if preset_platform else None) if name and name != launched_as]
    if launched_as and not (i_know_what_im_doing or marks.get('_camoucat_any_os')):
        refuse_other_os(asked, own_os, WARNINGS_DATA)
    if host_os is None:
        return os or launched_as or own_os, False
    host_name = OS_NAMES[host_os]
    preset_gpu = preset.get('webgl', {}) if preset else {}
    if (
        (os or host_name) != host_name
        or (preset_os or host_name) != host_name
        or preset_gpu.get('unmaskedVendor')
        or preset_gpu.get('unmaskedRenderer')
    ):
        raise ValueError(
            f'This browser renders its canvas as this {host_name} machine, so its contexts claim it and '
            'its own GPU. Launch it with canvas_noise=True to give a context another OS or a GPU.'
        )
    return host_name, True


def needs_exit_geo(
    webrtc_ip: Optional[str],
    geolocation: Optional[Dict[str, float]],
    context_kwargs: Dict[str, Any],
) -> bool:
    """Whether a context behind a proxy needs to look up where it exits."""
    return not (
        webrtc_ip
        and geolocation
        and 'timezone_id' in context_kwargs
        and 'locale' in context_kwargs
    )


def place_at_exit(
    geo: ExitGeo,
    webrtc_ip: Optional[str],
    geolocation: Optional[Dict[str, float]],
    context_kwargs: Dict[str, Any],
) -> Tuple[str, Dict[str, float]]:
    """Place a proxied context at the exit, keeping caller-provided values."""
    context_kwargs.setdefault('timezone_id', geo.timezone)
    if 'locale' not in context_kwargs:
        context_kwargs['locale'] = SELECTOR.from_region(geo.country).as_string
    return (
        webrtc_ip or geo.ip,
        geolocation or {'latitude': geo.latitude, 'longitude': geo.longitude},
    )


def new_context_options(
    fingerprint: Dict[str, Any],
    context_kwargs: Dict[str, Any],
    proxy: Optional[Dict[str, str]],
    geolocation: Optional[Dict[str, float]],
) -> Dict[str, Any]:
    """new_context() options for a generate_context_fingerprint() identity; the
    caller's own options win."""
    opts: Dict[str, Any] = {**fingerprint['context_options'], **context_kwargs}
    # The identity's no_viewport is a default: a viewport the caller asks for wins.
    if context_kwargs.get('viewport') and 'no_viewport' not in context_kwargs:
        opts.pop('no_viewport', None)
    # Playwright refuses a scale without a viewport: such a page has the browser's.
    if opts.get('no_viewport') and 'device_scale_factor' not in context_kwargs:
        opts.pop('device_scale_factor', None)
    if proxy:
        opts['proxy'] = proxy
    if geolocation:
        opts['geolocation'] = geolocation
        opts.setdefault('permissions', ['geolocation'])
    return opts


# The render node a headless launch draws with (headless_render_node); the browser's
# glxtest and GfxInfo read it. Empty or unset: Mesa's software rasterizer.
HEADLESS_RENDER_NODE_ENV = 'CAMOU_HEADLESS_RENDER_NODE'


# The pref a build with native headless rendering sets in its .cfg, which is named
# after the product or, in a build from before the rename, its alias. The browser
# change that added it is the one that reads HEADLESS_RENDER_NODE_ENV.
_NATIVE_HEADLESS_PREF = 'layers.gpu-process.allow-headless'


def _draws_headless_on_gpu(executable_path: Any) -> bool:
    """Whether the build at `executable_path` draws headless on a GPU; an older one draws in software."""
    for name in PRODUCT.names:
        try:
            cfg = build_file(executable_path, f'{name}.cfg').read_text(encoding='utf-8')
        except OSError:
            continue
        return f'defaultPref("{_NATIVE_HEADLESS_PREF}", true)' in cfg
    return False


def _draw_headless_on_gpu(env: Dict[str, Any], executable_path: Any) -> None:
    """Have a headless=True launch on Linux draw on a GPU, as a window does: the
    one already named in `env`, else CAMOUCAT_GPU's or the host's only or boot GPU.

    The display goes: 159.0-beta.49 ignores the named GPU when it has one, and
    headless Firefox needs none. It stays where there is no GPU, and for an
    older build, whose headless WebGL is the display's."""
    if (env.get('DISPLAY') or env.get('WAYLAND_DISPLAY')) and not _draws_headless_on_gpu(executable_path):
        if HEADLESS_RENDER_NODE_ENV in env:
            raise ValueError(
                'gpu: this browser build draws headless=True on the display, not on a GPU you name. '
                'Run `camoucat fetch` for a newer build, or unset DISPLAY and WAYLAND_DISPLAY.'
            )
        return
    if HEADLESS_RENDER_NODE_ENV not in env:
        node = headless_render_node(None)
        if node is None:
            return
        env[HEADLESS_RENDER_NODE_ENV] = node
    env.pop('DISPLAY', None)
    env.pop('WAYLAND_DISPLAY', None)


def warn_if_virtual_display_deprecated(
    display: Optional[VirtualDisplay], options: Dict[str, Any]
) -> None:
    """Point a headless='virtual' or 'virtual-gpu' launch to headless=True.

    `display` is the one start_virtual_display() started, so a caller's own X
    display (virtual_display=) never warns. Nor does a build whose headless mode
    can still be told from a window: there the display is the better choice."""
    path = options.get('executable_path')
    if display is None or not path:
        return
    if _draws_headless_on_gpu(path):
        _warn_from_caller(WARNINGS_DATA['virtual_display_deprecated'], FutureWarning)


def start_virtual_display(
    headless: Any, debug: Optional[bool], kwargs: Dict[str, Any]
) -> Tuple[Optional[VirtualDisplay], Any]:
    """Start the display headless='virtual' or 'virtual-gpu' asks for, or hand
    a headless=True launch on Linux the GPU gpu= names.

    Pops the display's own options from `kwargs` and points the launch at the
    display. Returns the display, or None, and the headless value to launch with.
    """
    gpu = kwargs.pop('gpu', None)
    require_gpu = kwargs.pop('require_gpu', None)
    env = environ if kwargs.get('env') is None else kwargs['env']
    if headless is True and _host_os_key() == 'lin':
        if require_gpu is not None:
            raise ValueError("require_gpu applies to headless='virtual-gpu' only")
        if gpu is not None:
            # 'software' is an empty name: unset, launch_options picks a card.
            kwargs['env'] = {**env, HEADLESS_RENDER_NODE_ENV: headless_render_node(gpu)}
        return None, headless
    if headless == 'virtual-gpu':
        display: VirtualDisplay = GpuDisplay(
            select_gpu(gpu), debug=bool(debug), require_gpu=require_gpu is not False
        )
        kwargs['firefox_user_prefs'] = {**GPU_PREFS, **(kwargs.get('firefox_user_prefs') or {})}
    elif gpu is not None or require_gpu is not None:
        raise ValueError(
            "gpu applies to headless='virtual-gpu' and headless=True on Linux; "
            "require_gpu to headless='virtual-gpu' only"
        )
    elif headless == 'virtual':
        # A passthrough browser reports the display's own size, so its display is a
        # common monitor rather than the 1x1 root an injected screen hides.
        # So does a host profile's. Only the lease says whether a profile is one, and
        # it is minted after this display starts, so every profile gets that monitor:
        # a drawn one injects its own screen over it.
        presents_display = kwargs.get('passthrough') or kwargs.get('profile') is not None
        screen = PASSTHROUGH_SCREEN if presents_display and not PRODUCT.getenv(SCREEN_KEY) else None
        display = VirtualDisplay(PRODUCT, debug=debug, screen=screen)
    else:
        return None, headless
    kwargs['virtual_display'] = display.get()
    if isinstance(getattr(display, 'size', None), tuple):
        _DISPLAY_SIZES[kwargs['virtual_display']] = display.size
    # Set for every display: a number is reused once its server is gone.
    _DISPLAY_GPUS[kwargs['virtual_display']] = (
        display.gpu.pci_address if isinstance(display, GpuDisplay) else host_machine.SOFTWARE
    )
    return display, False


def resolve_verstr(executable_path: Optional[Path] = None) -> str:
    """The Firefox version of the build about to launch: the named executable's
    own application.ini, or the installed release. A named executable without
    one raises, since claiming another build's version would leak in the UA."""
    if not executable_path:
        return installed_verstr()
    ini = build_file(executable_path, 'application.ini')
    for line in ini.read_text(encoding='utf-8').splitlines():
        if line.startswith('Version='):
            return line.split('=', 1)[1].strip()
    raise ValueError(f'{ini} names no Version')


# The Camoucat Pro lease or managed proxy session opened on this
# thread, released if the rest of the build fails.
_HELD = threading.local()


def _release_lease_on_failure(build: Any) -> Any:
    @wraps(build)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        _HELD.lease = None
        _HELD.proxy = None
        try:
            return build(*args, **kwargs)
        except BaseException:
            if _HELD.lease is not None:
                _HELD.lease.release("error")
            if _HELD.proxy is not None:
                _HELD.proxy.release("error")
            raise
        finally:
            _HELD.lease = None
            _HELD.proxy = None

    return wrapper


def _launches_pro_build(executable: str) -> Optional[pro.ProBuild]:
    """The Pro build at `executable`, read from the pro-build.json beside it;
    None for any other build. Nothing is downloaded or asked to find out."""
    return pro.read_build(build_file(executable, "pro-build.json"))


# The options that ask for Camoucat Pro, each with the value that asks for
# nothing: no managed proxy (managed=False) and this machine's own GPU
# (farm_gpu=False) are what every launch does, so they need no key.
_PRO_OPTIONS = ('profile', 'warm_plan', 'managed', 'farm_gpu', 'pool_profile', 'hardware')


def check_pro_options(options: Dict[str, Any], pro_key: Optional[str]) -> None:
    """Raise ProNotLaunched for the first Pro option asked for without a key."""
    for name in _PRO_OPTIONS:
        value = options.get(name)
        if value is not None and not (name in ('managed', 'farm_gpu') and value is False):
            pro.require_key(name, pro_key)
            return


def _lease_proxy(grants: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The managed proxy a lease grants, or None."""
    egress = grants.get("egress")
    if not egress:
        return None
    return {
        "server": egress["server"],
        "username": egress["username"],
        "password": egress["password"],
        # The managed proxy refuses local destinations, so they go direct.
        "bypass": "localhost,127.0.0.1,::1,*.local",
    }


def _choose_rendering(
    target_os: str, farm_gpu: Optional[bool], pro_request: Dict[str, Any],
    firefox_user_prefs: Dict[str, Any], i_know_what_im_doing: Optional[bool],
) -> None:
    """
    Where a Pro lease's identity renders. An identity Pro does not support on
    this machine (pro.identity_supported) launches all the same, with a
    warning, rendered here as a standard build renders it. A supported one
    renders on the farm when farm_gpu=True, or when farm_gpu is unset and
    pro.farm_by_default (a Windows identity from Linux); otherwise here. Here
    means the lease asks for no farm GPU and the build's render_local pref is
    set (a caller's own value of the pref wins).
    """
    supported = pro.warn_identity_os(target_os, i_know_what_im_doing=i_know_what_im_doing)
    farm = supported and (farm_gpu is True or (farm_gpu is None and pro.farm_by_default(target_os)))
    if farm:
        return
    pro_request["gpu"] = False
    firefox_user_prefs.setdefault(pro.RENDER_LOCAL_PREF, True)


log = logging.getLogger("camoucat.pro")

_OS_CODE = {"windows": "win", "macos": "mac", "linux": "lin"}

# The size of each virtual display start_virtual_display started, by its DISPLAY.
_DISPLAY_SIZES: Dict[str, Tuple[int, int]] = {}
# And the PCI address of the card each draws on, or host_machine.SOFTWARE for Xvfb, which has none.
_DISPLAY_GPUS: Dict[str, str] = {}


def presented_screen(
    headless: Any, virtual_display: Optional[str], env: Mapping[str, Any]
) -> List[Union[int, float]]:
    """
    The screen a browser launched with these options presents when nothing is
    drawn for it, as [width, height, scale]: the virtual display's, else
    Firefox's headless screen, else this machine's primary display.
    """
    if virtual_display and virtual_display in _DISPLAY_SIZES:
        return [*_DISPLAY_SIZES[virtual_display], 1]
    if headless:
        width, height = host_machine.HEADLESS_SCREEN
        try:
            width = int(env.get('MOZ_HEADLESS_WIDTH') or width)
            height = int(env.get('MOZ_HEADLESS_HEIGHT') or height)
        except (TypeError, ValueError):
            pass
        return [width, height, 1]
    return host_machine.primary_display() or [*host_machine.HEADLESS_SCREEN, 1]


def rendering_gpu(
    headless: Any, virtual_display: Optional[str], env: Mapping[str, Any], executable_path: Any
) -> Optional[str]:
    """
    What a browser launched with these options draws on: the PCI address of the
    card headless='virtual-gpu' or a headless launch on Linux was
    handed, or host_machine.SOFTWARE when no GPU draws. None when the launch
    doesn't say: a display it did not start, and macOS and Windows.
    """
    if virtual_display:
        return _DISPLAY_GPUS.get(virtual_display)
    # With a display left (_draw_headless_on_gpu), headless Firefox uses that display's GL.
    if not headless or _host_os_key() != 'lin' or env.get('DISPLAY') or env.get('WAYLAND_DISPLAY'):
        return None
    node = env.get(HEADLESS_RENDER_NODE_ENV)
    if not node or not _draws_headless_on_gpu(executable_path):
        return host_machine.SOFTWARE
    return next((gpu.pci_address for gpu in enumerate_gpus() if gpu.render_node == node), None)


def host_overrides(**options: Any) -> List[str]:
    """The options among these that name hardware, which a host profile otherwise takes from its machine."""
    return [
        name for name, value in options.items()
        if (value is True if name == 'canvas_noise' else value is not None)
    ]


def _apply_defaults(build: Any) -> Any:
    """Fill the options the caller left unset from the defaults file."""
    names = [p.name for p in signature(build).parameters.values() if p.kind is Parameter.KEYWORD_ONLY]

    @wraps(build)
    def wrapper(**kwargs: Any) -> Any:
        return build(**with_defaults(kwargs, names))

    return wrapper


def _passthrough_options(
    *,
    browser_binary: str,
    executable_path: Optional[Path],
    proxy_wire: Any,
    pro_key: Optional[str],
    proxy: Optional[Dict[str, str]],
    proxy_dns: Optional[str],
    addons: List[str],
    exclude_addons: Optional[List[Union[DefaultAddons, str]]],
    config: Dict[str, Any],
    firefox_user_prefs: Dict[str, Any],
    env: Dict[str, Union[str, float, bool]],
    args: List[str],
    headless: Any,
    humanize: HumanizeSetting,
    main_world_eval: Optional[bool],
    allow_addon_new_tab: Optional[bool],
    block_images: Optional[bool],
    block_webrtc: Optional[bool],
    block_webgl: Optional[bool],
    disable_coop: Optional[bool],
    enable_cache: Optional[bool],
    i_know_what_im_doing: bool,
    debug: Optional[bool],
    launch_options: Dict[str, Any],
) -> Dict[str, Any]:
    """launch_options() for passthrough=True: the behaviour options, and no
    identity. The browser gets a config of switches only (addons, main world,
    addon tabs) and the host's own fontconfig, so every value a page reads is
    this machine's."""
    if proxy_wire is not None:
        if _HELD.proxy is None:
            _HELD.proxy = ProxySession(proxy_wire, pro_key)
        proxy = _HELD.proxy.proxy()
    warn_passthrough(PRODUCT, proxy, i_know_what_im_doing)
    if proxy and proxy_carries_no_udp(str(proxy.get('server', ''))):
        LeakWarning.warn(WARNINGS_DATA['proxy_http_no_udp'], i_know_what_im_doing)
    apply_proxy_dns(proxy_dns, proxy, config, firefox_user_prefs, exit_looked_up=False)

    add_default_addons(addons, exclude_addons, browser_binary)
    if addons:
        confirm_paths(addons)
        config['addons'] = addons
    normalize_humanize(humanize)
    if main_world_eval:
        config['allowMainWorld'] = True
    if allow_addon_new_tab:
        config['allowAddonNewtab'] = True

    if block_images:
        LeakWarning.warn(WARNINGS_DATA['block_images'], i_know_what_im_doing)
    if disable_coop:
        LeakWarning.warn(WARNINGS_DATA['disable_coop'], i_know_what_im_doing)
    for on, pref, stock, toggled in (
        (block_images, 'permissions.default.image', 1, 2),
        (block_webrtc, 'media.peerconnection.enabled', True, False),
        (disable_coop, 'browser.tabs.remote.useCrossOriginOpenerPolicy', True, False),
    ):
        set_toggle_pref(firefox_user_prefs, pref, bool(on), stock, toggled, launch_options.get('user_data_dir'))
    if block_webgl:
        firefox_user_prefs['webgl.disabled'] = True
        LeakWarning.warn(WARNINGS_DATA['block_webgl'], i_know_what_im_doing)
    if enable_cache:
        merge_into(firefox_user_prefs, CACHE_PREFS)
    if debug:
        print('[DEBUG] Config:')
        pprint(config)

    warn_if_executable_predates_playwright(executable_path)
    validate_config(config, path=executable_path)

    proxy, proxy_auth = socks5_auth(proxy)
    result = {
        "executable_path": browser_binary,
        "args": args,
        "env": {
            **get_env_vars(config, OS_NAME, path=executable_path, fontconfig=False),
            **get_pref_env_vars(firefox_user_prefs),
            **(proxy_auth_env(proxy_auth) if proxy_auth else {}),
            **env,
        },
        "firefox_user_prefs": firefox_user_prefs,
        "headless": headless,
        **launch_options,
    }
    if proxy is not None:
        result["proxy"] = proxy
    return result


def _firefox_version(executable_path: Path) -> str:
    """The Firefox version of the build at `executable_path`, without Camoucat's release suffix."""
    return resolve_verstr(executable_path).split("-", 1)[0]


@_apply_defaults
@_release_lease_on_failure
@coherence.scoped_firefox_release
def launch_options(
    *,
    config: Optional[Dict[str, Any]] = None,
    os: Optional[ListOrString] = None,
    block_images: Optional[bool] = None,
    block_webrtc: Optional[bool] = None,
    block_webgl: Optional[bool] = None,
    disable_coop: Optional[bool] = None,
    webgl_config: Optional[Tuple[str, str]] = None,
    cpu: Optional[Dict[str, str]] = None,
    geoip: Optional[Union[str, bool]] = None,
    geoip_db: Optional[str] = None,
    humanize: HumanizeSetting = None,
    locale: Optional[Union[str, List[str]]] = None,
    addons: Optional[List[str]] = None,
    fonts: Optional[List[str]] = None,
    custom_fonts_only: Optional[bool] = None,
    exclude_addons: Optional[List[Union[DefaultAddons, str]]] = None,
    screen: Optional[Screen] = None,
    window: Optional[Tuple[int, int]] = None,
    fingerprint: Optional[Dict[str, Any]] = None,
    fingerprint_preset: Optional[Union[bool, Dict[str, Any]]] = None,
    ff_version: Optional[int] = None,
    headless: Optional[bool] = None,
    main_world_eval: Optional[bool] = None,
    allow_addon_new_tab: Optional[bool] = None,
    executable_path: Optional[Union[str, Path]] = None,
    browser: Optional[str] = None,
    firefox_user_prefs: Optional[Dict[str, Any]] = None,
    proxy: Optional[Dict[str, str]] = None,
    proxy_dns: Optional[Literal["doh", "exit"]] = None,
    enable_cache: Optional[bool] = None,
    args: Optional[List[str]] = None,
    env: Optional[Dict[str, Union[str, float, bool]]] = None,
    i_know_what_im_doing: Optional[bool] = None,
    debug: Optional[bool] = None,
    virtual_display: Optional[str] = None,
    pin_cpu_cores: Optional[bool] = None,
    canvas_noise: Optional[bool] = None,
    pro_key: Optional[str] = None,
    profile: Optional[str] = None,
    warm_plan: Optional[Literal["none", "standard", "continuous"]] = None,
    managed: Optional[Union[Managed, bool]] = None,
    farm_gpu: Optional[bool] = None,
    pool_profile: Optional[str] = None,
    hardware: Optional[Literal["drawn", "host"]] = None,
    display_profile: DisplayProfileOption = None,
    camera: Optional[bool] = None,
    passthrough: Optional[bool] = None,
    **launch_options: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Launches a new browser instance for Camoucat.
    Accepts all Playwright Firefox launch options, along with the following:

    Parameters:
        config (Optional[Dict[str, Any]]):
            Camoucat properties to use. (read https://github.com/daijro/camoucat/blob/main/README.md)
        os (Optional[ListOrString]):
            Operating system to use for the fingerprint generation.
            Can be "windows", "macos", "linux", or a list to randomly choose from.
            Default: this machine's own OS; a Pro build on Linux also draws Windows.
            Another OS needs Camoucat Pro, which renders it. A standard build raises
            UnsupportedOSSpoof unless `i_know_what_im_doing=True`, and takes this
            machine's OS from a list that names it.
        block_images (Optional[bool]):
            Whether to block all images.
        block_webrtc (Optional[bool]):
            Whether to block WebRTC entirely.
        block_webgl (Optional[bool]):
            Whether to block WebGL. To prevent leaks, only use this for special cases.
        disable_coop (Optional[bool]):
            Disables the Cross-Origin-Opener-Policy, allowing elements in cross-origin iframes,
            such as the Turnstile checkbox, to be clicked.
        geoip (Optional[Union[str, bool]]):
            Calculate longitude, latitude, timezone, country, & locale based on the IP address.
            Pass the target IP address to use, or `True` to find the IP address automatically.
        geoip_db (Optional[str]):
            Name of the GeoIP database to use (e.g., "GeoIP AIO by daijro").
            If not specified, uses the one chosen with `camoucat set --geoip`, or the default.
        humanize (Optional[Union[bool, dict]]):
            Driver-side humanization. True is `myuri()` on every channel; a dict takes
            `myuri()` or `raw()` from `camoucat.humanize` per channel (an omitted channel is
            `myuri()`), e.g. `{"mouse": myuri(move=my_move), "scroll": raw(), "seed": 1234}`;
            `myuri(**parts)` replaces parts of myuri's with your functions.
            The browser never humanizes input itself; each Playwright call is one event.
        locale (Optional[Union[str, List[str]]]):
            Locale(s) to use in Camoucat. The first listed locale will be used for the Intl API.
        addons (Optional[List[str]]):
            List of Firefox addons to use.
        fonts (Optional[List[str]]):
            Fonts to load into Camoucat (in addition to the default fonts for the target `os`).
            Takes a list of font family names that are installed on the system.
        custom_fonts_only (Optional[bool]):
            If enabled, OS-specific system fonts will be not be passed to Camoucat.
        exclude_addons (Optional[List[Union[DefaultAddons, str]]]):
            Default addons to exclude, e.g. ["UBO"] to launch without uBlock Origin.
        screen (Optional[Screen]):
            Constrains the screen dimensions of the generated fingerprint.
            Takes a camoucat.fingerprints.Screen instance.
        window (Optional[Tuple[int, int]]):
            Set a fixed window size instead of generating a random one
        fingerprint (Optional[Fingerprint]):
            Use a custom fpgen fingerprint. Note: Not all values will be implemented.
            If not provided, a random fingerprint will be generated based on the provided
            `os` & `screen` constraints.
        fingerprint_preset (Optional[Union[bool, Dict[str, Any]]]):
            Opt into using real fingerprint presets instead of fpgen.
            Pass `True` to use a random bundled preset, or pass a preset dict directly.
            By default (None), fpgen generates a unique fingerprint.
        ff_version (Optional[int]):
            Firefox version to use. Defaults to the current Camoucat version.
            To prevent leaks, only use this for special cases.
        headless (Optional[bool]):
            Whether to run the browser in headless mode. Defaults to False.
            Note: If you are running linux, passing headless='virtual' to Camoucat, AsyncCamoucat
            or launch_server will use Xvfb, and headless='virtual-gpu' a headless Xorg
            server bound to one GPU.
        main_world_eval (Optional[bool]):
            Whether to enable running scripts in the main world.
            To use this, prepend "mw:" to the script: page.evaluate("mw:" + script).
        allow_addon_new_tab (Optional[bool]):
            Whether to allow addon open new tabs. Defaults to False.
        executable_path (Optional[Union[str, Path]]):
            Custom Camoucat browser executable path.
        browser (Optional[str]):
            Select a specific installed browser version. Can be:
            - Repo/build like "official/beta.20"
            - Build alone like "beta.20"
            - Full version like "134.0.2-beta.20"
            The build must be installed; it is never downloaded.
            If not specified, uses the paired build. Raises ValueError with
            executable_path or CAMOUCAT_EXECUTABLE_PATH.
        firefox_user_prefs (Optional[Dict[str, Any]]):
            Firefox user preferences to set.
        proxy (Optional[Dict[str, str]]):
            Proxy to use for the browser.
            Note: If geoip is True, a request will be sent through this proxy to find the target IP.
        proxy_dns (Optional[Literal["doh", "exit"]]):
            Who resolves names behind a SOCKS5 proxy: 'exit' (default), the proxy; 'doh',
            the browser, by DoH through the proxy. Both use HTTP/3 where the proxy grants
            UDP ASSOCIATE, in a Camoucat newer than 159.0-beta.52. See docs/proxy-dns.md in
            the browser's repository.
        enable_cache (Optional[bool]):
            Cache previous pages, requests, etc (uses more memory).
        args (Optional[List[str]]):
            Arguments to pass to the browser.
        env (Optional[Dict[str, Union[str, float, bool]]]):
            Environment variables to set.
        debug (Optional[bool]):
            Prints the config being sent to Camoucat.
        virtual_display (Optional[str]):
            Virtual display number. Ex: ':99'. This is handled by Camoucat, AsyncCamoucat and launch_server.
        pin_cpu_cores (Optional[bool]):
            Pin the browser to navigator.hardwareConcurrency cores
            (Linux/Windows) so the fingerprint's own core count can be kept:
            a page timing N parallel workers then measures the number it was
            told. None (the default) pins where the OS can; False turns it
            off. It costs the browser the host's other cores and serializes
            concurrent launches. Off, the drawn count is still reported, and a
            page timing workers can measure the host's parallelism instead.
        pro_key (Optional[str]):
            Camoucat Pro key (cfp_live_...). Defaults to CAMOUCAT_PRO_KEY, then
            the key `camoucat login` stored. A Pro build is launched with a lease
            minted with it (see the README's "Camoucat Pro"); the lease is
            released when the browser closes, or at exit when these options are
            launched without NewBrowser/Camoucat.
        profile (Optional[str]):
            A Camoucat Pro profile's key (any name up to 64 characters). The
            browser presents the profile's identity, the same on every launch,
            and its state (cookies, storage, logins) is restored before the
            launch and synced back when it closes. Needs `os`; the launch is a
            persistent context.
        warm_plan (Optional[str]):
            The warm plan a new `profile` is created with: "none" (the default
            with your own `proxy`) is the only plan whose state syncs to this
            machine; "standard" and "continuous" profiles are kept warm in the
            cloud and launch with their identity only. Left out, the API decides.
        managed (Optional[Union[Managed, bool]]):
            A managed proxy, paid from the account's wallet: a Managed naming
            the provider, type, network and country wanted, True for the
            defaults, or False for none. Any build takes it with a Camoucat Pro
            key. Left out, a `profile` gets the default and a launch without
            one goes direct. With your own `proxy` there is none, and passing
            both raises ValueError.
        farm_gpu (Optional[bool]):
            Camoucat Pro: where WebGL, WebGPU and canvas are drawn. False draws
            them on this machine's GPU and sets the Pro build's
            camoufox.pro.render_local pref; it needs no key, and a standard
            build, which always renders here, takes it. True draws them on the
            Pro render farm's GPU, and raises ValueError on a Mac. Left out, a
            Windows identity launched from Linux uses the farm, and every other
            launch renders here. headless='virtual-gpu' sets False.
        pool_profile (Optional[str]):
            Camoucat Pro's own pool warmer only: the pool profile ('prf_<uuid>')
            this launch presents, so its lease draws on the GPU that profile is
            pinned to. Any other account's mint is refused.
        hardware (Optional[str]):
            The hardware half of a new Camoucat Pro `profile`: "drawn" (the
            default) draws a whole identity, and "host" makes a host profile,
            whose hardware is the machine it launches on. Pro draws and keeps
            its fonts and voices, and syncs its state; the browser presents this
            machine's own platform, user agent, cores, screen, GPU and media
            devices, never rendered on the farm. Later launches need not pass
            it: the profile says what it is. screen, webgl_config, cpu or canvas_noise=True
            draw that hardware again, as a standard launch does, with a warning:
            the profile then no longer presents its machine.
        display_profile (Optional[Union[bytes, str, Path, bool]]):
            The display's ICC colour profile, which ICC-tagged images are converted to
            (a page reads it from their decoded pixels): ICC bytes or a path, e.g. one
            recorded with GetICMProfileW on a real machine. Default (None or False):
            the browser's own, the host display's as stock Firefox uses.
        camera (Optional[bool]):
            Draw an identity of a machine that has a webcam, for pages that need one and
            for camera(page). Default (None or False): some have one and some have none,
            as real machines do. Grants nothing: a page still has to be allowed it.
        passthrough (Optional[bool]):
            Launch the browser as this machine's own: no identity is drawn or sent,
            so pages read this machine's user agent, screen, GPU, fonts, timezone and
            languages. Behaviour options (proxy, headless, addons, humanize, block_*)
            still apply; an option that sets an identity raises ValueError, and so
            does a Camoucat Pro build, which launches with its lease's identity.
        webgl_config (Optional[Tuple[str, str]]):
            Use a specific WebGL vendor/renderer pair. Passed as a tuple of (vendor, renderer).
            The pair must be one fpgen has recorded from Firefox on `os`
            (camoucat.webgl.firefox_gpus); any other raises ValueError.
        cpu (Optional[Dict[str, str]]):
            The CPU the identity computes as: {'arch': 'x86' or 'arm',
            'manufacturer': ...}, either key optional (a manufacturer implies
            its arch). Firefox never reports it, but canvas pixels, Web Audio
            samples, encoded Opus, relaxed-SIMD wasm and NaN signs differ
            between x86-64 and ARM64, and canvas and Opus between Intel and AMD;
            the browser computes them as the claimed CPU does. Manufacturers per
            OS: macos x86 intel, arm apple; windows x86 intel or amd, arm
            qualcomm; linux x86 intel or amd, arm apple, qualcomm, broadcom,
            nvidia, ampere, rockchip, mediatek, amlogic or allwinner. A pair no
            machine on the OS has (an AMD Mac, an Apple x86 CPU), or one the
            GPU contradicts (an Apple GPU on x86, an Intel iGPU on AMD), raises
            ValueError. Without `os`, the OS is drawn among those with a
            recorded GPU for the CPU. By default the CPU follows the GPU (Apple
            GPU: Apple ARM; Intel iGPU or Intel Mac: Intel; Radeon iGPU: AMD)
            and a core count only Intel ships, otherwise x86 drawn 81% Intel,
            as among Firefox's x86 users.
        canvas_noise (Optional[bool]):
            Replace canvas and WebGL readback with random data, as
            privacy.resistFingerprinting does in LibreWolf, Tor Browser and
            Mullvad Browser. Stock Firefox does not, so it warns. By default
            (None) an identity on the host's OS that names no GPU claims none
            and keeps the browser's own GPU and canvas, uncovered (native); it
            is on whenever the identity claims another OS or names a GPU
            (webgl_config, a preset's, or webGl:* config keys), whose canvas
            would otherwise show the host.
        **launch_options (Dict[str, Any]):
            Additional Firefox launch options.

    Camoucat Pro has not opened yet: without a Camoucat Pro key (pro_key,
    CAMOUCAT_PRO_KEY or `camoucat login`), profile, warm_plan, managed,
    farm_gpu, pool_profile and hardware, and a Pro build, raise ProNotLaunched, before
    anything is downloaded (managed=False and farm_gpu=False ask for nothing:
    every launch can draw on this machine's GPU). Pro supports an identity of
    this machine's OS, or Windows from Linux or Windows; any other launches
    too, with a warning, rendered on this machine. A Mac never renders remotely.
    """
    # Before anything is downloaded, written or leased.
    check_pro_options(
        {'profile': profile, 'warm_plan': warm_plan, 'managed': managed, 'farm_gpu': farm_gpu,
         'pool_profile': pool_profile, 'hardware': hardware},
        pro_key,
    )
    pro.check_farm_gpu(farm_gpu)
    if passthrough:
        # Before anything is downloaded: the caller asked for two launches at once.
        check_passthrough(PRODUCT, {
            'config': config, 'os': os, 'fingerprint': fingerprint, 'fingerprint_preset': fingerprint_preset,
            'webgl_config': webgl_config, 'cpu': cpu, 'screen': screen, 'window': window, 'fonts': fonts,
            'custom_fonts_only': custom_fonts_only, 'locale': locale, 'geoip': geoip,
            'canvas_noise': canvas_noise, 'pin_cpu_cores': pin_cpu_cores, 'ff_version': ff_version,
        })
        if display_profile not in (None, False):
            raise ValueError('passthrough=True keeps the display\'s own colour profile: pass no display_profile.')
        if camera:
            raise ValueError('passthrough=True keeps this machine\'s own cameras: pass no camera.')
    # The launch fills these in, so it works on copies: a caller's mapping
    # reused for a second launch would otherwise carry the first identity's
    # values in, as if the caller had set them.
    config = dict(config or {})
    addons = list(addons or [])
    args = list(args or [])
    firefox_user_prefs = dict(firefox_user_prefs or {})

    # Set default values for optional arguments
    if headless is None:
        headless = False
    # The caller's own prefs, before the launcher adds any: a display profile
    # never replaces one of these.
    _user_pref_keys = set(firefox_user_prefs)
    if custom_fonts_only is None:
        custom_fonts_only = False
    if i_know_what_im_doing is None:
        i_know_what_im_doing = False
    # Keep per-launch overrides isolated from the process environment and from
    # mappings supplied by callers. In particular, DISPLAY must not outlive the
    # virtual display that owns it.
    env = dict(environ) if env is None else dict(env)
    # CAMOUCAT_EXECUTABLE_PATH points every launch at a specific build without
    # threading the path through each call site; the CI runners set it for the
    # browser/tests/playwright/patches guards, which construct AsyncCamoucat directly.
    _env_executable = (PRODUCT.getenv('EXECUTABLE_PATH') or '').strip()
    if browser:
        if executable_path or _env_executable:
            raise ValueError(
                f'browser={browser!r} selects an installed build, but '
                f'{"executable_path" if executable_path else PRODUCT.env_var("EXECUTABLE_PATH")} '
                'names a binary too. Pass one of them.'
            )
        # A selected build is launched like a caller's own binary: its files
        # are read from beside it, and the paired build is neither used nor fetched.
        executable_path = selected_launch_path(browser)
    elif executable_path is None and _env_executable:
        executable_path = _env_executable
    # A build the caller named (executable_path, browser= or the variable) is
    # launched exactly as named: only the default build follows Pro releases.
    caller_named_build = executable_path is not None
    if isinstance(executable_path, str):
        # Convert executable path to a Path object
        executable_path = Path(abspath(executable_path))

    # Resolve the binary that will launch before reading its version:
    # launch_path() downloads the browser when none is installed, and the
    # identity has to match the Firefox that actually runs.
    browser_binary = str(executable_path) if executable_path else launch_path()
    # Before anything else reads the build: the directory it probes is named after it.
    ensure_browser_profile_dir(env, browser_binary)
    # Here and not only in NewBrowser, so a caller that launches with these
    # options itself (Playwright's launch(), a Pro lease) gets the same GPU.
    if headless is True and _host_os_key() == 'lin':
        _draw_headless_on_gpu(env, browser_binary)
    # Juggler focuses the window before each action, and on macOS Gecko takes the
    # focus from the user's app for it, at every page and click (daijro/camoucat#739).
    # The page stays focused without it (tribal rule driven-pages-stay-focused).
    if not headless and _host_os_key() == 'mac':
        firefox_user_prefs.setdefault('mozilla.widget.raise-on-setfocus', False)

    # A Pro build does not start without a lease. The caller's own lease file,
    # if they hold one, wins, as every other variable in the environment does.
    pro_build = _launches_pro_build(browser_binary)
    leased = pro_build is not None and pro.LEASE_FILE_ENV not in env
    if leased:
        pro.require_key(f'The Camoucat Pro build at {browser_binary}', pro_key)
    pro_request: Dict[str, Any] = {}
    if profile is not None:
        pro_request["profile"] = profile
    if warm_plan is not None:
        if profile is None:
            raise ValueError("warm_plan applies to a profile: pass profile too.")
        pro_request["warm_plan"] = warm_plan
    if hardware is not None:
        if profile is None:
            raise ValueError("hardware applies to a profile: pass profile too.")
        if hardware not in ("drawn", "host"):
            raise ValueError(f"hardware is 'drawn' or 'host', not {hardware!r}.")
        pro_request["hardware"] = hardware
    wire = managed_request(managed, profile=profile, proxy=proxy)
    # A Pro build's managed proxy is a section of its lease, and your own proxy tells the lease to add
    # none. A standard build has no lease: it opens a proxy session of its own, below, and only when the
    # launch asked for one, so nobody is put on a metered proxy they did not choose.
    proxy_wire = None
    if pro_build is None:
        if wire not in (None, False):
            proxy_wire = wire
    elif wire is not None and (leased or managed is not None):
        pro_request["managed"] = wire
    if pool_profile is not None:
        if profile is not None:
            raise ValueError("pool_profile and profile conflict: a warm launch presents a pool profile.")
        pro_request["pool_profile"] = pool_profile
    if farm_gpu is True and not leased:
        raise ValueError(
            f"farm_gpu=True is a lease option, and this launch carries its own {pro.LEASE_FILE_ENV}."
            if pro_build
            else "farm_gpu=True needs a Camoucat Pro build: a standard build renders on this machine."
        )
    if pro_request and not leased:
        raise ValueError(
            "profile, warm_plan, managed, pool_profile and hardware are lease options, and this launch carries its own "
            f"{pro.LEASE_FILE_ENV}."
            if pro_build
            else "profile, warm_plan, pool_profile and hardware need a Camoucat Pro build."
        )
    # What the lease adds to the environment, after every launch rule.
    pro_env: Dict[str, str] = {}

    # Left to the draw, a Pro identity's OS is one Pro supports here: this
    # machine's, or Windows (pro.identity_oses). Any other the caller names
    # launches with a warning, once it is drawn.
    if pro_build is not None and os is None and cpu is None:
        os = pro.identity_oses()

    profiled = profile is not None and pro_build is not None
    if profiled:
        if not isinstance(os, str):
            raise ValueError("A profile launch needs `os`: the one OS its identity presents.")
        check_valid_os(os)
        if (
            fingerprint is not None
            or fingerprint_preset
            or config
            or "user_data_dir" in launch_options
        ):
            raise ValueError(
                "A profile carries its own identity and browser state: pass no config, fingerprint, "
                "fingerprint_preset or user_data_dir with it."
            )
    if leased and not caller_named_build:
        # A newer release of the same target, when one is published, is the
        # build that launches in place of the default one.
        from .pro_update import newest

        newer = newest(pro_build, browser_binary, pro_key)
        if newer != browser_binary:
            executable_path, browser_binary = Path(newer), newer
            pro_build = pro.read_build(build_file(browser_binary, "pro-build.json"))
    # This machine's class, sent with every mint (host_machine): read once, before the first.
    machine = (
        host_machine.machine_class(
            presented_screen(headless, virtual_display, env),
            rendering_gpu(headless, virtual_display, env, browser_binary),
        )
        if leased
        else None
    )
    # A host profile presents this machine's hardware: nothing of it is drawn, unless the caller names some.
    host_hardware = False
    if profiled:
        if hardware == "host":
            # Never on the farm: its hardware is this machine's, GPU included.
            if farm_gpu:
                log.warning("camoucat-pro: a host profile renders on this machine's own GPU; farm_gpu=True is ignored")
            pro_request["gpu"] = False
            firefox_user_prefs.setdefault(pro.RENDER_LOCAL_PREF, True)
        else:
            _choose_rendering(_OS_CODE[os], farm_gpu, pro_request, firefox_user_prefs, i_know_what_im_doing)
        from .pro_profile import open_profile
        from .pro_state import require_extra

        require_extra()  # before the lease, which would be minted for nothing
        _HELD.lease = pro.acquire(pro_build, _OS_CODE[os], pro_key, pro_request, machine)

        identity, user_data_dir = open_profile(_HELD.lease, _firefox_version(Path(browser_binary)))
        if identity.get("hardware") == "host":
            firefox_user_prefs.setdefault(pro.RENDER_LOCAL_PREF, True)
            overrides = host_overrides(screen=screen, webgl_config=webgl_config, cpu=cpu, canvas_noise=canvas_noise)
            if overrides:
                LeakWarning.warn(
                    WARNINGS_DATA['host_profile_override'].format(options=', '.join(overrides)), i_know_what_im_doing
                )
            host_hardware = not overrides
        # The identity is the bundle's, whole: nothing is drawn for it here.
        config = identity["config"]
        fingerprint = identity["fingerprint"]
        os = identity["os"]
        ff_version = identity["ff_version"]
        exclude_addons = identity["exclude_addons"]
        i_know_what_im_doing = True
        firefox_user_prefs.update(identity["firefox_user_prefs"])
        _user_pref_keys.update(identity["firefox_user_prefs"])
        launch_options["user_data_dir"] = str(user_data_dir)

    # Handle virtual display
    if virtual_display:
        env['DISPLAY'] = virtual_display
        # Virtual display uses Xvfb (X11). If the host session forces Wayland via env vars,
        # GTK/Firefox may try Wayland and ignore DISPLAY, breaking Xvfb usage.
        env['GDK_BACKEND'] = 'x11'
        env.pop('WAYLAND_DISPLAY', None)
        env["MOZ_ENABLE_WAYLAND"] = "0"

    if passthrough:
        if leased:
            # A Pro build starts with a lease, so a passthrough launch takes one
            # for this machine's own OS, rendered here: the page sees this machine.
            if profile is not None or pool_profile is not None:
                raise ValueError(
                    'passthrough=True presents this machine, and a profile presents its own identity: '
                    'pass one of them.'
                )
            pro_request["gpu"] = False
            firefox_user_prefs.setdefault(pro.RENDER_LOCAL_PREF, True)
            _HELD.lease = pro.acquire(pro_build, pro.host_os_code(), pro_key, pro_request, machine)
            env[pro.LEASE_FILE_ENV] = str(_HELD.lease.path)
            proxy = _lease_proxy(_HELD.lease.grants) or proxy
        return _passthrough_options(
            browser_binary=browser_binary, executable_path=executable_path, proxy_wire=proxy_wire,
            pro_key=pro_key, proxy=proxy, proxy_dns=proxy_dns,
            addons=addons, exclude_addons=exclude_addons, config=config, firefox_user_prefs=firefox_user_prefs,
            env=env, args=args, headless=headless, humanize=humanize,
            main_world_eval=main_world_eval, allow_addon_new_tab=allow_addon_new_tab,
            block_images=block_images, block_webrtc=block_webrtc, block_webgl=block_webgl,
            disable_coop=disable_coop, enable_cache=enable_cache, i_know_what_im_doing=i_know_what_im_doing,
            debug=debug, launch_options=launch_options,
        )

    # Warn the user for manual config settings
    if not i_know_what_im_doing:
        warn_manual_config(config)
    # Get the Firefox version
    if ff_version:
        ff_version_str = str(ff_version)
        LeakWarning.warn(WARNINGS_DATA['ff_version'], i_know_what_im_doing)
    else:
        ff_version_str = resolve_verstr(executable_path).split('.', 1)[0]
    # Every GPU drawn or checked from here on (the OS for the CPU too) is one this Firefox reports.
    coherence.set_firefox_major(ff_version_str)
    _os_asked = bool(os)
    if cpu is not None:
        os = _os_for_cpu(cpu, os)
    elif not os and not webgl_config and config.get('navigator.userAgent'):
        # The rest of the identity is drawn for the OS the caller's user agent names.
        os = OS_NAMES[determine_ua_os(config['navigator.userAgent'])]
    _caller_keys = frozenset(config)

    # Snapshot which domains the USER set before fingerprint generation fills in
    # the rest. The post-generation fix-ups below must
    # only touch generated values, never override what the user passed.
    _user_set_navigator = is_domain_set(config, 'navigator.')
    _user_set_arch = is_domain_set(config, 'navigator.platform', 'navigator.oscpu')
    _user_set_screen_window = is_domain_set(config, 'screen.', 'window.')
    _user_set_media_devices = is_domain_set(config, 'mediaDevices:')
    _user_set_fonts = bool(fonts) or is_domain_set(config, 'fonts')
    _user_set_voices = is_domain_set(config, 'voices', 'voices:speechd')
    _user_set_dnt = 'navigator.doNotTrack' in config
    _user_set_gpc = 'navigator.globalPrivacyControl' in config
    _user_set_accept_encoding = 'headers.Accept-Encoding' in config
    drop_audio_seed(config)

    # The salt that makes every seeded draw belong to this identity (see
    # fingerprints.identity_salt): stable when the caller pinned the identity
    # -- a Fingerprint, a preset dict, or their own config naming the UA --
    # and fresh otherwise.
    if fingerprint is not None:
        _identity_salt = identity_salt(fingerprint)
    elif isinstance(fingerprint_preset, dict):
        _identity_salt = identity_salt(fingerprint_preset)
    elif 'navigator.userAgent' in config:
        _identity_salt = identity_salt(dict(config))
    else:
        _identity_salt = identity_salt()

    # Assert the target OS is valid
    if os:
        check_valid_os(os)

    # webgl_config requires OS to be set
    elif webgl_config:
        raise ValueError('OS must be set when using webgl_config')

    if pro_build is None:
        os = standard_identity_os(
            os, OS_NAMES.get(_host_os_key() or ''), WARNINGS_DATA, i_know_what_im_doing, asked=_os_asked
        )

    # Resolve the binary that will launch before reading its version:
    # launch_path() downloads the browser when none is installed, and the
    # identity has to match the Firefox that actually runs.
    browser_binary = str(executable_path) if executable_path else launch_path()
    # Before anything else reads the build: the directory it probes is named after it.
    ensure_browser_profile_dir(env, browser_binary)
    warn_if_package_outdated()

    # The default addons are the ones that build bundles, beside its binary
    add_default_addons(addons, exclude_addons, browser_binary)

    # Confirm all addon paths are valid
    if addons:
        confirm_paths(addons)
        config['addons'] = addons


    # Generate a fingerprint
    _used_preset = False
    if fingerprint is not None:
        # User passed a custom fingerprint
        if not i_know_what_im_doing:
            check_custom_fingerprint(fingerprint)
    elif fingerprint_preset:
        # User opted into real fingerprint presets
        if isinstance(fingerprint_preset, dict):
            preset = fingerprint_preset
        else:
            preset = get_random_preset(os=os, ff_version=ff_version_str)
        if preset:
            merge_into(config, from_preset(preset, ff_version_str, salt=_identity_salt))
            _used_preset = True

    # Bound the geometry to the real display. The generator drops the bound when
    # nothing fits it, so it is re-applied after generation as well.
    # `headless` and "is there a display to probe" are separate questions: passing
    # `headless or has_display(env)` made a headful run on a real display look like a
    # headless one to get_screen_cons(), which then skipped the bound entirely.
    screen_cons = screen or (get_screen_cons(headless) if has_display(env) else None)

    # The window.* keys the caller sized: their own, and on a caller's screen or
    # window the ones window= gives the drawn fingerprint.
    _caller_window_keys = {key for key in _caller_keys if key.startswith('window.')}

    if host_hardware:
        # A host profile presents this machine: its platform, user agent, cores,
        # screen, GPU and media devices are the browser's own, and none is drawn.
        # A window size is not hardware, so the caller's is kept.
        if window:
            config['window.outerWidth'], config['window.outerHeight'] = int(window[0]), int(window[1])
    elif not _used_preset and fingerprint is None:
        # Default: synthetic generation via fpgen (infinite unique fingerprints)
        fingerprint = generate_fingerprint(
            screen=screen_cons,
            window=window,
            os=os,
        )
        if window and _user_set_screen_window:
            _caller_window_keys.update(
                f'window.{box}{axis}' for box in ('outer', 'inner') for axis in ('Width', 'Height'))

    if not _used_preset and fingerprint is not None:
        # Inject the generated fingerprint into the config
        merge_into(
            config,
            from_fpgen(fingerprint, ff_version_str),
        )

    target_os = get_target_os(config)
    if pro_build is None and not i_know_what_im_doing:
        # A fingerprint or preset the caller passed names its own OS.
        refuse_other_os([OS_NAMES[target_os]], OS_NAMES.get(_host_os_key() or ''), WARNINGS_DATA)
    if cpu is not None:
        config.update(coherence.resolve_cpu(cpu, target_os))

    # The display scale is part of the drawn identity, as its screen is: a
    # MacBook's 1512x982 is only ever recorded at 2. fpgen.yml leaves it
    # unmapped, and unmapped the page reported this host's scale instead. A
    # drawn ratio no display offers is a browser zoom that shrank the CSS sizes
    # (1760x990 at 1.0909 is a 1920x1080 monitor at 110%): it moves to the
    # display's scale with the geometry rescaled, so the screen is the display
    # it was recorded on. Here, before the display clamp and the available area
    # are derived from it. A caller's layout.css.devPixelsPerPx is the scale the
    # page renders at, so a zoomed ratio moves to that instead: otherwise the
    # page reports one devicePixelRatio and matches another in
    # matchMedia('(resolution)').
    if not _used_preset and isinstance(fingerprint, dict) and not _user_set_screen_window:
        try:
            caller_scale = float(firefox_user_prefs.get('layout.css.devPixelsPerPx') or -1)
        except (TypeError, ValueError):
            caller_scale = -1.0
        coherence.claim_display_scale(config, fingerprint, target_os, caller_scale if caller_scale > 0 else None)

    if leased and _HELD.lease is None:
        _choose_rendering(target_os, farm_gpu, pro_request, firefox_user_prefs, i_know_what_im_doing)
    if leased and _HELD.lease is None and pro_request.get("gpu") is not False and not block_webgl:
        # The farm draws only the GPUs it has, so the identity claims one of them, and the mint names
        # it: the lease is drawn on that GPU, never on one the page's WebGL strings do not claim.
        served = pro.served_gpus(pro_build, target_os, pro_key)
        if served:
            if not webgl_config and not (config.get('webGl:vendor') and config.get('webGl:renderer')):
                drawn = sample_webgl_for_screen(
                    target_os, config.get('screen.width'), config.get('screen.height'),
                    seed=identity_seed(config, _identity_salt),
                    cores=config.get('navigator.hardwareConcurrency'),
                    cpu=config,
                    renderers=served,
                )
                config['webGl:vendor'], config['webGl:renderer'] = drawn['webGl:vendor'], drawn['webGl:renderer']
            # A caller's or a preset's pair the farm does not serve is refused by the mint, loudly.
            pro_request["persona"] = list(webgl_config or (config['webGl:vendor'], config['webGl:renderer']))
    if leased:
        if _HELD.lease is None:
            _HELD.lease = pro.acquire(pro_build, target_os, pro_key, pro_request, machine)
        lease = _HELD.lease
        pro_env[pro.LEASE_FILE_ENV] = str(lease.path)
        grants = lease.grants
        if grants.get("egress"):
            proxy = _lease_proxy(grants)
            if geoip is None:
                geoip = grants["egress"].get("exit_ip") or True
        # A profile's bundle leaves timezone and locale to the exit it runs behind.
        if grants.get("profile") and geoip is None:
            geoip = True
        if grants.get("gpu"):
            pro_env[pro.RENDER_FILE_ENV] = str(lease.render_path)
            firefox_user_prefs.update(grants["gpu"]["prefs"])
            _user_pref_keys.update(grants["gpu"]["prefs"])
            # The farm draws the canvas on the identity's own OS, so there is nothing to cover.
            if canvas_noise is None:
                canvas_noise = False
            # The farm is reached directly: the page's proxy is for the page, and one that cannot reach
            # the render gateway leaves every farm call waiting on a route that never opens.
            if proxy:
                farm_host = urlsplit(grants["gpu"]["render"]["endpoint"]).hostname
                bypass = [entry for entry in (proxy.get("bypass") or "").split(",") if entry]
                proxy = {**proxy, "bypass": ",".join([*bypass, farm_host])}

    if proxy_wire is not None:
        if _HELD.proxy is None:
            _HELD.proxy = ProxySession(proxy_wire, pro_key)
        proxy = _HELD.proxy.proxy()
        if geoip is None:
            geoip = _HELD.proxy.egress.get("exit_ip") or True

    # A preset whose screen is a phone viewport is not a real desktop device;
    # the floor is normally skipped for presets, on the assumption that a preset
    # IS a real machine, which 736x414 disproves.
    if not host_hardware and not _user_set_screen_window and coherence.screen_is_implausible(config):
        coherence.repair_screen_orientation(config)
        raise_screen_to_modern_floor(config)

    # Correct fingerprint inconsistencies that leak as headless /
    # impossible-geometry tells, unless the user is driving these themselves.
    if not _user_set_arch and not host_hardware:
        fix_navigator_arch(config, target_os)
    if not _user_set_navigator and not host_hardware:
        fix_hardware_concurrency(config, target_os=target_os)
    if not _user_set_screen_window and not host_hardware:
        # Lift netbook-era geometry to something current hardware reports,
        # before the display clamp below so a genuinely small real monitor
        # still wins (#729). Synthetic draws only: a preset is a real device,
        # internally consistent by construction, and two of the bundled v150
        # presets genuinely report sub-netbook screens (736x414, 960x540).
        # Rewriting those to 1366x768 would break the very coherence #729 is
        # about, and _user_set_screen_window is read before the preset merges
        # in, so it does not cover this.
        if not _used_preset:
            raise_screen_to_modern_floor(config)
        # Headful on a real monitor only: this bound exists so the window fits
        # the screen it is drawn on. headless has no window to overflow, and
        # headless='virtual' reaches here as headless=False (see async_api) with
        # a 1x1 Xvfb (virtdisplay.py) that is not a real screen.
        if headless is False and not virtual_display and screen_cons:
            fit = _physical_scale(config)
            clamp_screen_to_display(config, screen_cons.max_width and int(screen_cons.max_width / fit),
                                    screen_cons.max_height and int(screen_cons.max_height / fit))

    if not host_hardware:
        # The page reads the available screen and touch points baseline
        # protection reports for the claimed OS, whatever the config says, so a
        # caller's screen claims them too (daijro/camoucat#1131). Drawn window
        # values are then fitted inside it; the caller's own are kept.
        follow_baseline_protection(config, target_os)
        caller_window = {key: config[key] for key in _caller_window_keys if key in config}
        clamp_window_dimensions(config)
        config.update(caller_window)
        if not _user_set_screen_window:
            clamp_window_position(config)

    # Deliberately NOT setting window.history.length. It used to be pinned to a
    # random 1-5 because browser.sessionhistory.max_entries=0 left the real
    # session history empty, so the honest value was 0 -- an impossible number,
    # since the HTML spec guarantees a browsing context always keeps its current
    # entry. browser/settings/camoucat.cfg now runs Firefox's stock max_entries, so the
    # real value starts at 1 and grows with each navigation.
    #
    # Pinning it on top of that is strictly worse than leaving it alone: the
    # value would no longer move across navigations, and a fresh tab would claim
    # a depth of, say, 4 while history.back() -- which reads the real session
    # history -- does nothing. Any page can check that pair. A build that
    # implements the key declares it in its own properties.json, with the floor
    # it needs, and callers set it by hand.

    # Update fonts list
    if fonts:
        config['fonts'] = fonts

    if custom_fonts_only:
        firefox_user_prefs['gfx.bundled-fonts.activate'] = 0
        if fonts:
            LeakWarning.warn(WARNINGS_DATA['custom_fonts_only'], i_know_what_im_doing)
        else:
            raise ValueError('No custom fonts were passed, but `custom_fonts_only` is enabled.')
    elif not _user_set_fonts or not config.get('fonts'):
        # Draw the font subset HERE, after every identity fix-up above, so the
        # seed sees the final UA/screen/cores/GPU: the same presented identity
        # always gets the same font list (#442/#765). A draw the fingerprint
        # generator made earlier from a partial config is replaced.
        os_name = OS_NAMES.get(target_os, 'macos')
        try:
            config['fonts'] = _generate_random_font_subset(
                os_name,
                seed=identity_seed(config, _identity_salt),
                # host's own OS on macOS/Windows: the real system fonts are used
                # (font-hijacker.patch keeps the bundle inactive), so only the
                # OS base is claimed
                native=(target_os in ('mac', 'win') and _host_os_key() == target_os),
            )
        except (OSError, ValueError) as e:
            FallbackWarning.warn(
                'Drawing the font list', f"every font fonts.json lists for {target_os}", e,
                config.get('navigator.userAgent'),
            )
            update_fonts(config, target_os)

    # Draw the identity's media devices (counts + OS-style labels/groups from
    # media-devices.json, seeded by the identity) unless the caller set any
    # mediaDevices: key. An empty enumerateDevices() list is a headless tell;
    # a wrong label after a grant is a spoof tell.
    if not _user_set_media_devices and not host_hardware:
        set_media_devices_defaults(config, _identity_salt, camera=bool(camera))

    # A caller's display ICC profile, which tagged images are converted to
    # (display_profile.py).
    apply_display_profile(firefox_user_prefs, _user_pref_keys, display_profile)

    # Scrollbars: a stock Firefox on a GNOME/KDE desktop and on macOS draws
    # overlay scrollbars (no layout gutter, scrollbar-width "auto"). On Windows it
    # follows the OS: Windows 11's default ("Always show scrollbars" off) is
    # overlay -- stock 152.0.4 on a Win11 laptop measures 0 px -- while Windows 10
    # draws classic 17 px ones. Headless Firefox reports the classic kind, and
    # upstream Playwright hid them outright, which a page can read back. Pin the
    # look-and-feel to the claimed OS so headless == headed == stock, and for
    # Windows to the version the identity's font draw presents
    # (WINDOWS_11_MARKER_FONTS): Win11 fonts with classic scrollbars
    # is a pair no real machine produces.
    if target_os == 'win':
        presented_fonts = config.get('fonts') or []
        windows_11 = not presented_fonts or any(
            font in presented_fonts for font in WINDOWS_11_MARKER_FONTS
        )
        firefox_user_prefs.setdefault('ui.useOverlayScrollbars', 1 if windows_11 else 0)
    else:
        firefox_user_prefs.setdefault('ui.useOverlayScrollbars', 1)

    # Headless Firefox on Linux has no GTK: its look-and-feel is a table of
    # stand-ins (system colors, system fonts, drag threshold, scrollbar
    # behaviour) a page reads. A ui.* pref comes before that table, so headless
    # reads what stock reads on the desktop a Linux identity claims
    # (headless-desktop.json). Headed, GTK gives the desktop's own values.
    if headless is True and target_os == 'lin' and _host_os_key() == 'lin':
        for pref, value in HEADLESS_DESKTOP['lin']['prefs'].items():
            firefox_user_prefs.setdefault(pref, value)

    # Stock doubles a wheel's lines on Windows and Linux and never on macOS, and
    # a page reads the result in deltaY (docs/input-dispatch.md).
    firefox_user_prefs.setdefault('mousewheel.system_scroll_override.enabled', target_os != 'mac')

    # Only macOS Firefox has -moz-osx-font-smoothing (and its -webkit- alias);
    # the host build decides, and a page that lists a style's properties sees it.
    firefox_user_prefs.setdefault('layout.css.osx-font-smoothing.enabled', target_os == 'mac')

    # A Windows identity on another host: answers that come from the host
    # build's platform code are set to what stock Windows Firefox gives. A
    # Windows host already gives them, so nothing is set there.
    if target_os == 'win' and _host_os_key() != 'win':
        # Math.sin/cos/tan/pow: the last bit differs between glibc (or
        # fdlibm) and the Windows CRT, so one call identifies the host OS.
        # windows-crt-math.patch computes them as the CRT does, and its
        # guard compares them with stock Firefox on Windows.
        firefox_user_prefs.setdefault('javascript.options.use_ucrt_math', True)

        # Keyboard: Windows' shortcut tables instead of GTK's text bindings
        # (Ctrl+Up/Down to line start/end, Alt+Backspace undo, Shift+Delete
        # with no selection deletes), AltGr as keyCode 18 rather than 225,
        # and Ctrl+Backspace/Delete in rich text deleting a word from a
        # selection's start (windows-keyboard.patch).
        config.setdefault('input:windowsKeyboard', True)

        for pref, value in WINDOWS_BEHAVIOUR_PREFS.items():
            firefox_user_prefs.setdefault(pref, value)

        # WebCodecs H.264 encoding: Windows Firefox always has Media
        # Foundation's encoder; Linux Firefox only the system FFmpeg's
        # (libavcodec with libx264), so on a host without it
        # VideoEncoder.isConfigSupported('avc1...') is false, which no
        # Windows machine answers. It is not faked: an encoder that says yes
        # and cannot encode is worse.
        if _host_os_key() == 'lin' and not ctypes.util.find_library('avcodec'):
            LeakWarning.warn(WARNINGS_DATA['no_h264_encoder'], i_know_what_im_doing)

        # The scrollbars pinned above are drawn by the host build's theme: on
        # a Linux host a Windows 10 identity's classic scrollbars measured
        # 12 px (GTK's) where stock Firefox on Windows draws 17. Draw Windows'
        # own (widget.non-native-theme.scrollbar.style: 4 Windows 10, 5
        # Windows 11), 17 px: only Windows' build reads a system metric.
        overlay = firefox_user_prefs.get('ui.useOverlayScrollbars')
        firefox_user_prefs.setdefault('widget.non-native-theme.scrollbar.style', 5 if overlay else 4)

    # Per-character font fallback, LINUX ONLY. Gecko's GlobalFontFallback walks
    # the shared font list for a family whose charmap covers the character; in a
    # content process with async fallback on it hits the
    # `!family.IsFullyInitialized()` branch, schedules a cmap load and SKIPS the
    # family, so the first measurement of a character only one bundled family
    # provides returns the primary family's .notdef. Linux takes that path for
    # every fallback (gfxPlatformGtk::UseCmapsDuringSystemFallback is true), so
    # the font-hijacker fix that restored this on macOS cannot reach it here.
    # Measured 2026-09-15, 32px canvas `serif`, U+0870: .notdef 19.0 with async
    # on, a real glyph (9.25) with it off; stock Firefox resolves it.
    # macOS must NOT get this: it uses the platform (CoreText) fallback, where
    # forcing the synchronous scan changed the face picked for U+1E9E in Futura
    # (21.733 stock -> 27.267) -- measured on a stock Mac mini, 1/14 families
    # regressed. Windows is untested until a Windows build exists.
    if target_os == 'lin':
        firefox_user_prefs.setdefault('gfx.font_rendering.fallback.async', False)

    # Storage quota, from the host's own disk. A page reads the group limit
    # through navigator.storage.estimate().quota; see
    # _stock_profile_disk_capacity_kb for how Gecko derives it. Playwright's
    # profile is a throwaway directory under the system temp dir, which on a
    # tmpfs /tmp is a RAM-sized volume, so leaving Gecko to measure it reports a
    # disk this machine does not have. Pinning the limit instead -- camoucat.cfg
    # used to set 50 GiB, which is exactly nsRFPService::GetSpoofedStorageLimit()
    # -- reports 10 GiB on every host, including hosts whose real disk is far
    # smaller and whose stock Firefox therefore reports capacity / 10.
    _quota_limit_kb = _stock_profile_disk_capacity_kb()
    if _quota_limit_kb:
        firefox_user_prefs.setdefault(_QUOTA_FIXED_LIMIT_PREF, _quota_limit_kb)

    # Bundled fonts: on macOS and Windows the package's font bundle is
    # registered on top of the system fonts, and a bundled face of a family
    # the system also has (Papyrus, Helvetica, ...) wins the lookup with
    # metrics that differ from the real one (measured 2026-09-14 on a stock
    # Mac mini: bundled Papyrus 224.3 px vs the system's 247.3 px). When the
    # identity is the host's own OS the real system fonts ARE the right ones.
    # `gfx.bundled-fonts.activate` cannot do it from here (a `once` pref the
    # font list reads before profile prefs apply), so font-hijacker.patch
    # skips the activation itself whenever navigator.platform is the host's;
    # the font draw above claims only the OS base in that case (`native`).

    # navigator.doNotTrack and navigator.globalPrivacyControl are pref-backed: the
    # getters, the worker getters and the DNT / Sec-GPC headers all read the same
    # pref, so they are applied as prefs (daijro/camoucat#760). Stock Firefox 152
    # reports "unspecified" and false, so a generated value is dropped unless the
    # caller set it.
    #
    # screen.colorDepth is left as drawn: real macOS reports 30 and Windows /
    # Linux 24, and the CSS `color` feature follows the spoofed depth
    # (screen-spoofing.patch), so pinning it would only misreport macOS.

    if not _user_set_dnt:
        config.pop('navigator.doNotTrack', None)
    if not _user_set_gpc:
        config.pop('navigator.globalPrivacyControl', None)
    dnt = config.get('navigator.doNotTrack')
    firefox_user_prefs['privacy.donottrackheader.enabled'] = dnt is not None and str(dnt) == '1'
    gpc = config.get('navigator.globalPrivacyControl')
    firefox_user_prefs['privacy.globalprivacycontrol.enabled'] = bool(gpc) if gpc is not None else False

    # Accept-Encoding: stock Firefox advertises "gzip, deflate, br, zstd" over
    # https and only "gzip, deflate" over http; a forced header value is sent
    # on both (measured 2026-09-14: br/zstd on a plain-http echo). Firefox's
    # own value is already what the identity claims, so the generated header
    # is dropped unless the caller set it.
    if not _user_set_accept_encoding:
        config.pop('headers.Accept-Encoding', None)

    # A proxied identity is a machine at the exit: its position, timezone and
    # locale are the exit's. Without geoip a page that is allowed location gets
    # no position there (or, where Firefox can locate, this host's), so a real
    # proxy resolves the exit through itself whenever the geoip extra is
    # installed; the caller's geoip=False or own coordinates win.
    if (
        geoip is None
        and ALLOW_GEOIP
        and proxy
        and 'localhost' not in proxy.get('server', '')
        and not is_domain_set(config, 'geolocation')
    ):
        geoip = True

    # Set geolocation
    if geoip:
        geoip_allowed()  # Assert that geoip is allowed

        if geoip is True:
            # Find the user's IP address
            if proxy:
                geoip = public_ip(Proxy(**proxy).as_string())
            else:
                geoip = public_ip()

        # Spoof WebRTC if not blocked
        if not block_webrtc:
            if valid_ipv4(geoip):
                set_into(config, 'webrtc:ipv4', geoip)
            elif valid_ipv6(geoip):
                set_into(config, 'webrtc:ipv6', geoip)

        geolocation = get_geolocation(geoip, geoip_db=geoip_db)
        geo_config = geolocation.as_config()
        for key, value in geo_config.items():
            config.setdefault(key, value)

        # Without a proxy, a site that has an IPv6 address sees this host's,
        # not the IPv4 address the identity was drawn from. Keep IPv6 only when
        # it places the host where the identity does; otherwise the browser
        # behaves as on an IPv4-only network.
        if not proxy and valid_ipv4(geoip) and not _keeps_ipv6(
            geo_config, geoip_db, i_know_what_im_doing
        ):
            config['network:ipv4Only'] = True

    # A page that receives a position without a prompt must also see
    # permissions.query({name: 'geolocation'}) report "granted" -- that is
    # what a real Firefox with a stored site grant does. The C++ auto-grant
    # alone delivers the fix while the Permissions API still says "prompt",
    # which is an incoherence a page can test (daijro/camoucat#769). The
    # allow-by-default pref is the same state a user creates by choosing
    # "Always allow", so both APIs agree without any per-site permission.
    if 'geolocation:latitude' in config and 'geolocation:longitude' in config:
        firefox_user_prefs.setdefault('permissions.default.geo', 1)

    # Raise a warning when a proxy is being used without spoofing geolocation.
    # This is a very bad idea; the warning cannot be ignored with i_know_what_im_doing.
    elif (
        proxy
        and 'localhost' not in proxy.get('server', '')
        and not is_domain_set(config, 'geolocation')
    ):
        LeakWarning.warn(WARNINGS_DATA['proxy_without_geoip'])

    # An HTTP proxy carries no UDP: WebRTC and HTTP/3 then act as on a machine whose firewall drops every
    # datagram, which few people's does. A SOCKS5 proxy with UDP ASSOCIATE sends them from the exit.
    if proxy and proxy_carries_no_udp(str(proxy.get('server', ''))):
        LeakWarning.warn(WARNINGS_DATA['proxy_http_no_udp'], i_know_what_im_doing)

    apply_proxy_dns(proxy_dns, proxy, config, firefox_user_prefs, exit_looked_up=bool(geoip))

    # Set locale
    if locale:
        handle_locales(locale, config)

    # Select the browser's UI locale to match the Intl locale. Every
    # package bakes in Firefox's language packs as packaged locales
    # (browser/scripts/inject-locales.py); without this pref the browser stays en-US, so
    # a spoofed fr-FR localizes Intl/number/date formatting while
    # input.validationMessage and XML parse errors stay English -- a mix no real
    # Firefox produces (a Mozilla fr build localizes both). Gecko negotiates the
    # value against the packaged locales exactly as a localized build does
    # (fr-FR -> fr, pt-BR -> pt-BR), falling back to en-US. Always set: an EMPTY
    # value would follow the host OS locale now that more than en-US is packaged.
    if config.get('locale:language'):
        requested = '-'.join(
            part
            for part in (
                config['locale:language'],
                config.get('locale:script'),
                config.get('locale:region'),
            )
            if part
        )
    else:
        requested = 'en-US'
    firefox_user_prefs.setdefault('intl.locale.requested', requested)

    # Stock learns its home region from a network lookup this launch turns off,
    # and writes it here. Without it the search service offers the region-less
    # engine list (a German identity lacked Ecosia and Startpage) and the DoH
    # rollout, which decides by region, never decides at all.
    if config.get('locale:region'):
        firefox_user_prefs.setdefault('browser.search.region', config['locale:region'])

    # Spoof the speech-synthesis voice list.
    #
    # This has to fail CLOSED. Firefox registers the host's speech-dispatcher /
    # SAPI / NSSpeech voices unless something stops it, and nsSynthVoiceRegistry
    # only stops it when Camoucat owns the list. Leaving `voices` unset -- which
    # the old `except Exception: pass` did on any generation failure -- exposed
    # every native voice on the box (14805 espeak-ng entries on a stock Linux
    # install) under a fingerprint claiming macOS or Windows: it both leaks the
    # real host OS and contradicts the rest of the profile (#731).
    #
    # Drawn after the locale is resolved (locale= or geoip): the Windows voice
    # list is the display language's pack, so an fr-FR identity has French
    # voices, not the en-US ones.
    if not _user_set_voices or ('voices' not in config and 'voices:speechd' not in config):
        os_name_v = OS_NAMES.get(target_os, 'macos')
        voice_locale = config.get('navigator.language')
        if config.get('locale:language'):
            voice_locale = '-'.join(
                part for part in (config['locale:language'], config.get('locale:region')) if part
            )
        try:
            config.update(draw_voice_config(
                os_name_v, voice_locale, seed=identity_seed(config, _identity_salt)
            ))
        except (OSError, ValueError, KeyError) as e:
            # An empty list still blocks the host's voices (see below), so a
            # generation failure degrades to "no voices" rather than "all of
            # the host's".
            FallbackWarning.warn(
                'Drawing the speech voices', 'no speech voices', e, config.get('navigator.userAgent')
            )
            config['voices'] = []

    # Pin the block explicitly instead of relying on a non-empty list to imply
    # it, so an empty list -- or one whose entries the browser rejects as
    # malformed -- cannot fall through to the host's native voices. set_into
    # leaves an explicit caller value alone.
    set_into(config, 'voices:blockIfNotDefined', True)

    # humanize runs in the driver (camoucat._humanize_playwright): checked here,
    # and nothing of it reaches the browser's config.
    normalize_humanize(humanize)

    # Enable the main world context creation
    if main_world_eval:
        set_into(config, 'allowMainWorld', True)

    # Allow addon open new tabs
    if allow_addon_new_tab:
        set_into(config, 'allowAddonNewtab', True)

    # Fresh profiles get a toggle's pref only when on. A persistent profile
    # may need the stock value written once to clear an earlier toggled value.
    if block_images:
        LeakWarning.warn(WARNINGS_DATA['block_images'], i_know_what_im_doing)
    if disable_coop:
        LeakWarning.warn(WARNINGS_DATA['disable_coop'], i_know_what_im_doing)
    for on, pref, stock, toggled in (
        (block_images, 'permissions.default.image', 1, 2),
        (block_webrtc, 'media.peerconnection.enabled', True, False),
        (disable_coop, 'browser.tabs.remote.useCrossOriginOpenerPolicy', True, False),
    ):
        set_toggle_pref(firefox_user_prefs, pref, bool(on), stock, toggled, launch_options.get('user_data_dir'))
    # A persistent context takes its context options here.
    if launch_options.get('is_mobile'):
        LeakWarning.warn(WARNINGS_DATA['is_mobile'], i_know_what_im_doing)

    # Drop values the source supplied that this identity cannot keep, before the
    # WebGL pool below defers to them (a preset's own GPU pair wins over
    # sampling). Here, not earlier, because the check reads the core count and
    # the screen, which the host's core cap and the display clamp can lower.
    if not host_hardware:
        warn_kept_incoherent(coherence.drop_incoherent_source_values(config, target_os, _caller_keys))

    named_gpu = webgl_config or (config.get('webGl:vendor'), config.get('webGl:renderer'))
    cover_canvas, native_gpu = plan_rendering(
        target_os,
        canvas_noise,
        (named_gpu[0], named_gpu[1]) if all(named_gpu) else None,
    )
    if cover_canvas:
        add_canvas_placeholder(firefox_user_prefs)
        LeakWarning.warn(WARNINGS_DATA['canvas_noise'], i_know_what_im_doing)

    if block_webgl:
        firefox_user_prefs['webgl.disabled'] = True
        LeakWarning.warn(WARNINGS_DATA['block_webgl'], i_know_what_im_doing)
    elif native_gpu:
        # The browser reports its own GPU and WebGL parameters: no webGl:* key
        # and no WebGL pref, as stock Firefox on this machine.
        pass
    else:
        # A pair the caller named, or the preset's own GPU, keeps its name and
        # gets that device's recorded parameters. webgl_for_gpu raises for a GPU
        # fpgen has never seen: the caller asked for something that does not exist.
        if webgl_config:
            webgl_fp = webgl_for_gpu(target_os, *webgl_config, seed=identity_seed(config, _identity_salt))
        elif config.get('webGl:vendor') and config.get('webGl:renderer'):
            webgl_fp = webgl_for_gpu(
                target_os, config['webGl:vendor'], config['webGl:renderer'],
                seed=identity_seed(config, _identity_salt),
            )
        else:
            # Synthetic path: keep the GPU coherent with the screen fpgen
            # already picked. Sampling the two independently yields pairs no
            # real machine ships -- a discrete desktop GPU behind a 1024x600
            # panel -- which consistency checks read as masking (#729).
            webgl_fp = sample_webgl_for_screen(
                target_os, config.get('screen.width'), config.get('screen.height'),
                seed=identity_seed(config, _identity_salt),
                cores=config.get('navigator.hardwareConcurrency'),
                cpu=config,
            )
        enable_webgl2 = webgl_fp.pop('webGl2Enabled')

        # Merge the WebGL fingerprint into the config
        merge_into(config, webgl_fp)
        # Set the WebGL preferences
        merge_into(
            firefox_user_prefs,
            {
                'webgl.enable-webgl2': enable_webgl2,
                'webgl.force-enabled': True,
            },
        )

    # The CPU follows the GPU, so it is drawn once the GPU is final. A CPU the
    # caller named that the GPU contradicts (a preset's, webgl_config's, the
    # host's) is no machine at all.
    if cpu is not None:
        _conflict = coherence.cpu_conflict(config, target_os)
        if _conflict:
            raise ValueError(f'cpu={cpu!r}: {_conflict}')
    # A native identity computes as this machine's CPU does, as its GPU draws:
    # no CPU is drawn for it (general.cpu_identity stays 0), unless named.
    if not native_gpu or cpu is not None:
        set_cpu_default(config, target_os, _identity_salt)

    # Every identity passes the whole-identity checks, whatever built it: a
    # generated fingerprint, a bundled preset, or a config the caller wrote.
    # The pools are sampled independently -- navigator and screen from the
    # generator, GPU from fpgen's WebGL records, fonts and voices from their own
    # catalogues -- so a machine that never existed can be assembled from parts
    # that are each fine on their own. See coherence.py.
    # A host profile's hardware is a real machine's, coherent by construction.
    _incoherent = [] if host_hardware else coherence.apply(config, target_os, _caller_keys)
    warn_kept_incoherent(_incoherent)
    if _incoherent and debug:
        for _violation in _incoherent:
            print(f'Incoherent identity ({_violation.rule}): {_violation.detail}')

    # The browser computes canvas, audio, Opus, wasm and NaNs as the claimed
    # CPU does (cpu-identity.patch). A build without the patch ignores the pref
    # and computes as the host does.
    _cpu_pref = cpu_identity_pref(config)
    if _cpu_pref:
        firefox_user_prefs.setdefault('general.cpu_identity', _cpu_pref)
    if vpx_realtime_only(config, target_os):
        firefox_user_prefs.setdefault('media.libvpx.realtime_only', True)

    # Render at the claimed display scale, so (resolution) and the CSS geometry
    # agree with devicePixelRatio as on the real machine (#933). That includes 1:
    # on a HiDPI host the host's own scale would otherwise reach (resolution).
    if config.get('window.devicePixelRatio'):
        firefox_user_prefs.setdefault('layout.css.devPixelsPerPx', f"{float(config['window.devicePixelRatio']):g}")
    if headless is False and not virtual_display and screen_cons:
        fit = _physical_scale(config, firefox_user_prefs)
        for axis, cap in (('Width', screen_cons.max_width), ('Height', screen_cons.max_height)):
            size = config.get(f'window.outer{axis}')
            if cap and size and size * fit > cap:
                raise ValueError(
                    f'window.outer{axis} {size} at display scale {fit:g} needs {size * fit:g} pixels, '
                    f'but this monitor has {cap}. Pass a smaller screen and window, or run headless.'
                )

    if not native_gpu:
        set_webgpu(firefox_user_prefs, target_os, (config.get('webGl:vendor'), config.get('webGl:renderer')))

    # Cache previous pages, requests, etc (uses more memory)
    if enable_cache:
        merge_into(firefox_user_prefs, CACHE_PREFS)

    # Print the config if debug is enabled
    if debug:
        print('[DEBUG] Config:')
        pprint(config)

    apply_launch_rules(target_os, config, firefox_user_prefs, _user_pref_keys, env, path=executable_path)

    # Validate the config
    warn_if_executable_predates_playwright(executable_path)
    validate_config(config, path=executable_path)

    # A SOCKS5 proxy's credentials go to Juggler, not through Playwright, which
    # refuses them (socks5_auth).
    proxy, proxy_auth = socks5_auth(proxy)

    # Prepare environment variables to pass to Camoucat
    env_vars = {
        **get_env_vars(config, target_os, path=executable_path),
        **get_pref_env_vars(firefox_user_prefs),
        **(proxy_auth_env(proxy_auth) if proxy_auth else {}),
        **env,
    }
    env_vars.update(pro_env)

    result = {
        "executable_path": browser_binary,
        "args": args,
        "env": env_vars,
        "firefox_user_prefs": firefox_user_prefs,
        "headless": headless,
        **(launch_options if launch_options is not None else {}),
    }
    # Only include proxy if it's not None (Playwright 1.55+ validates this)
    # https://github.com/coryking/camoufox/commit/1336e8e509e8c12a896a09d9ee51f131f739f106
    # Thanks @coryking
    if proxy is not None:
        result["proxy"] = proxy

    return result
