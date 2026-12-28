"""
Which operating system an identity may claim on this machine.

A standard browser renders text, graphics and maths as this machine does, so
an identity on another OS contradicts what a page measures. Only a Pro build
renders another OS, so a standard launch claims this machine's, and asking for
another one is refused unless the caller accepts the leaks.
"""

from pathlib import Path
from typing import Iterable, List, Mapping, Optional, Union

from .._warnings import LeakWarning
from ..exceptions import UnsupportedOSSpoof
from .pkgman import build_file

_TITLES = {'windows': 'Windows', 'macos': 'macOS', 'linux': 'Linux'}


def is_pro_build(executable: Union[str, Path]) -> bool:
    """Whether the browser at `executable` is a Pro build: it ships pro-build.json."""
    return build_file(executable, 'pro-build.json').is_file()


def pro_renders(host: Optional[str]) -> List[str]:
    """The OSes a Pro build renders on a `host` machine: its own, and Windows on Linux."""
    return [name for name in (host, 'windows' if host == 'linux' else None) if name]


def refuse_other_os(names: Iterable[str], host: Optional[str], messages: Mapping[str, str]) -> None:
    """Raise UnsupportedOSSpoof if any of `names` is another OS than this `host` machine's."""
    other = [name for name in names if name != host]
    if not host or not other:
        return
    pro = [name for name in other if name in pro_renders(host)]
    raise UnsupportedOSSpoof(
        messages['cross_os_pro' if pro else 'cross_os_unsupported'].format(
            identity=' or '.join(_TITLES.get(name, name) for name in pro or other), host=_TITLES.get(host, host)
        )
    )


def standard_identity_os(
    os: Union[None, str, Iterable[str]],
    host: Optional[str],
    messages: Mapping[str, str],
    accepted: Optional[bool],
    asked: bool = True,
) -> Union[None, str, List[str]]:
    """
    The OSes a standard launch draws from. `os` is what was asked for, or, with
    `asked` False, what the other options allow (the OSes a `cpu` runs);
    `accepted` is that the caller takes the leaks of another OS.

    With nothing asked it is this machine's. A list that names this machine's
    OS among others is narrowed to it with a warning, since the caller is happy
    with any of them; anything else on another OS is refused.
    """
    if not host:
        return os if os is None or isinstance(os, str) else list(os)
    names = [os] if os and isinstance(os, str) else list(os or [host])
    if host in names and not (asked and accepted):
        if asked and set(names) != {host}:
            LeakWarning.warn(messages['cross_os_narrowed'].format(host=_TITLES.get(host, host)), False)
        return host
    if not accepted:
        refuse_other_os(names, host, messages)
    return names[0] if len(names) == 1 else names
