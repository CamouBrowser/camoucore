"""Playwright server mode: this launcher's binding of camoucore.launcher.server."""

from typing import Any, Dict

from camoucore.launcher.server import (  # noqa: F401 -- part of this module's API
    LAUNCH_SCRIPT,
    Server,
    camel_case,
    get_nodejs,
    to_camel_case_dict,
)

from .defaults import with_defaults
from .gpudisplay import GpuDisplay, prove_gpu
from .humanize import driven_channels
from .product import PRODUCT
from .utils import launch_options, start_virtual_display, warn_if_virtual_display_deprecated


def _server_options(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    kwargs = with_defaults(kwargs)
    # The client drives the pages, so this process has nothing to report on.
    kwargs.pop('telemetry', None)
    return kwargs


SERVER = Server(
    PRODUCT,
    launch_options=launch_options,
    start_virtual_display=start_virtual_display,
    driven_channels=driven_channels,
    gpu_display=GpuDisplay,
    prove_gpu=prove_gpu,
    prepare=_server_options,
    check_display=warn_if_virtual_display_deprecated,
)

launch_server = SERVER.launch_server
