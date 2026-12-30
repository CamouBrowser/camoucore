"""Playwright server mode: this launcher's binding of camoucore.launcher.server."""

from camoucore.launcher.server import (  # noqa: F401 -- part of this module's API
    LAUNCH_SCRIPT,
    Server,
    camel_case,
    get_nodejs,
    to_camel_case_dict,
)

from .gpudisplay import GpuDisplay, prove_gpu
from .humanize import driven_channels
from .pro import PRO
from .product import PRODUCT
from .utils import launch_options, start_virtual_display

SERVER = Server(
    PRODUCT,
    launch_options=launch_options,
    start_virtual_display=start_virtual_display,
    driven_channels=driven_channels,
    gpu_display=GpuDisplay,
    prove_gpu=prove_gpu,
    # A Pro build's lease lives as long as the server.
    claim=lambda options, _display: PRO.claim(options),
)

launch_server = SERVER.launch_server
