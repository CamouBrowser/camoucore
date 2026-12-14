"""
The pieces of a launcher's launch code that do not depend on its engine: a
config's merge and lookups, the virtual display tied to the browser's close,
the driver a launch pins, and the wrapping of a browser's context factories.
"""

import inspect
import json
import re
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple, Union

from typing_extensions import TypeAlias

from camoucore.exceptions import InvalidPropertyType
from camoucore.virtdisplay import VirtualDisplay

from .gpudisplay import GpuDisplay, async_prove_gpu, prove_gpu

ListOrString: TypeAlias = Union[Tuple[str, ...], List[str], str]


def merge_into(target: Dict[str, Any], source: Dict[str, Any]) -> None:
    """
    Merges new keys/values from the source dictionary into the target dictionary.
    Given that the key does not exist in the target dictionary.
    """
    for key, value in source.items():
        if key not in target:
            target[key] = value


def is_domain_set(config: Dict[str, Any], *properties: str) -> bool:
    """
    Checks if a domain is set in the config.
    """
    for prop in properties:
        # A trailing . or : makes it a prefix
        if prop[-1] in ('.', ':'):
            if any(key.startswith(prop) for key in config):
                return True
        elif prop in config:
            return True
    return False


@lru_cache(maxsize=None)
def _timezones() -> FrozenSet[str]:
    path = Path(__file__).parent.parent / 'timezones.json'
    return frozenset(json.loads(path.read_text(encoding='utf-8'))['zones'])


def validate_timezone(zone: str) -> None:
    """
    Raises unless ICU, which the browsers resolve `timezone` with, knows the
    zone: a name in its list, spelled exactly, or a GMT offset. A browser given
    any other answers in the host's zone or crashes without naming the value.
    """
    if zone in _timezones() or re.fullmatch(r'GMT[+-]([01]?[0-9]|2[0-3])(:?[0-5][0-9])?', zone, re.I):
        return
    raise InvalidPropertyType(
        f"Invalid timezone {zone!r}: expected an IANA name, spelled exactly, such as 'Europe/Paris' or 'UTC'."
    )


def driver_pid(playwright: Any) -> Optional[int]:
    """PID of the Playwright driver that will spawn the browser (its children
    inherit the CPU affinity we set on it)."""
    try:
        impl = getattr(playwright, '_impl_obj', playwright)
        return int(impl._connection._transport._proc.pid)
    except Exception:
        return None


# Playwright emulates four media features on every context it creates, whether
# or not the caller asked: `colorScheme` defaults to "light" and reducedMotion /
# forcedColors / contrast to their no-preference values. That is an override, not
# a passthrough -- the page then reports it whatever the host is set to, so a
# desktop in dark mode still reads `(prefers-color-scheme: light)`, where the
# stock browser on that machine reads dark (measured 2026-09-18, headed on a
# private Xvfb with GTK_THEME=Adwaita:dark: stock dark, the launcher light, the
# launcher with these defaults dark). "no-override" is Playwright's own opt-out:
# it sends no emulation at all and the browser answers from the host.
STOCK_MEDIA_DEFAULTS = {
    'color_scheme': 'no-override',
    'reduced_motion': 'no-override',
    'forced_colors': 'no-override',
    'contrast': 'no-override',
}


def wrap_context_factories(target: Any, adjust: Any = None, created: Any = None) -> Any:
    """Run `adjust(kwargs)` before every new_page()/new_context() call on
    `target`, and `created(context)` with the context each one made."""
    for name in ('new_page', 'new_context'):
        original = getattr(target, name, None)
        if original is None:
            continue

        def wrap(original: Any, name: str) -> Any:
            def made(result: Any) -> Any:
                created(result.context if name == 'new_page' else result)
                return result

            @wraps(original)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if adjust:
                    adjust(kwargs)
                # Works for both sync and async: async returns the coroutine,
                # which the caller awaits as usual (or `finish` does, to see
                # the context it made).
                result = original(*args, **kwargs)
                if not created:
                    return result
                if inspect.isawaitable(result):

                    async def finish() -> Any:
                        return made(await result)

                    return finish()
                return made(result)

            return wrapper

        setattr(target, name, wrap(original, name))
    return target


async def async_attach_vd(browser: Any, virtual_display: Optional[VirtualDisplay] = None) -> Any:
    """
    Attaches the virtual display to the async browser cleanup, and on a GPU
    display checks the browser renders on the GPU.
    """
    if not virtual_display:  # Skip if no virtual display is provided
        return browser

    _close = browser.close

    async def new_close(*args: Any, **kwargs: Any):
        try:
            await _close(*args, **kwargs)
        finally:
            virtual_display.kill()

    browser.close = new_close

    if isinstance(virtual_display, GpuDisplay):
        try:
            await async_prove_gpu(browser, virtual_display)
        except BaseException:
            await browser.close()
            raise

    return browser


def sync_attach_vd(browser: Any, virtual_display: Optional[VirtualDisplay] = None) -> Any:
    """
    Attaches the virtual display to the sync browser cleanup, and on a GPU
    display checks the browser renders on the GPU.
    """
    if not virtual_display:  # Skip if no virtual display is provided
        return browser

    _close = browser.close

    def new_close(*args: Any, **kwargs: Any):
        try:
            _close(*args, **kwargs)
        finally:
            virtual_display.kill()

    browser.close = new_close

    if isinstance(virtual_display, GpuDisplay):
        try:
            prove_gpu(browser, virtual_display)
        except BaseException:
            browser.close()
            raise

    return browser
