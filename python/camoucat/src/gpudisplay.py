"""headless='virtual-gpu': a headless Xorg server pinned to one GPU. This
launcher's binding of camoucore.launcher.gpudisplay, and Firefox's GPU prefs."""

from typing import Any, Dict

from camoucore.launcher import gpudisplay as _core
from camoucore.launcher.gpudisplay import (  # noqa: F401 -- part of this module's API
    ACTIVE_VT,
    GPU_SCREEN,
    GPU_WAIT_S,
    PROBE_PAGE,
    SERVER_FLAGS,
    SETTLE_S,
    SYSTEM_CONFIG_DIR,
    VENDORS,
    X11_SETUP,
    XORG_WRAPPERS,
    XWRAPPER_CONFIG,
    XWRAPPER_SETTINGS,
    GpuDevice,
    VirtualGpu,
    async_prove_gpu,
    drew_on_gpu,
    enumerate_gpus,
    prove_gpu,
    setup_problems,
)

from ._warnings import WARNINGS_DATA
from .product import PRODUCT

VIRTUAL_GPU = VirtualGpu(PRODUCT, WARNINGS_DATA)

# Names the card when the `gpu` launch option is not given.
GPU_ENV_VAR: str = VIRTUAL_GPU.gpu_env_var
GPU_WAIT_ENV_VAR: str = VIRTUAL_GPU.gpu_wait_env_var

select_gpu = VIRTUAL_GPU.select_gpu
headless_render_node = VIRTUAL_GPU.headless_render_node
xorg_config = VIRTUAL_GPU.xorg_config
config_name = VIRTUAL_GPU.config_name
setup_command = VIRTUAL_GPU.setup_command
setup_script = VIRTUAL_GPU.setup_script

# Firefox's GPU paths, on by default for this display only; the caller's prefs
# win. webgl.force-enabled is set by every launch already. Forcing the
# accelerated canvas made 2D canvas match Windows Firefox on the same card.
GPU_PREFS: Dict[str, Any] = {
    'gfx.webrender.all': True,
    'layers.acceleration.force-enabled': True,
    'gfx.x11-egl.enabled': True,
    'gfx.canvas.accelerated': True,
    'gfx.canvas.accelerated.force-enabled': True,
}


class GpuDisplay(_core.GpuDisplay):
    __doc__ = _core.GpuDisplay.__doc__
    virtual_gpu = VIRTUAL_GPU
