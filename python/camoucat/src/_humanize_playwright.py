"""
myuri's smart actions on Playwright pages: camoucore.launcher._humanize_playwright,
run with this launcher's humanize setting.
"""

from camoucore.launcher._humanize_playwright import (  # noqa: F401 -- tests and callers reach these
    _FRAME_ORIGIN,
    _VIEWPORT,
    _Host,
)

from .humanize import HUMANIZE

check = HUMANIZE.check
attach = HUMANIZE.attach
