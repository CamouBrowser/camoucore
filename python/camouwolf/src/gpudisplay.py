"""headless='virtual-gpu': a headless Xorg server pinned to one GPU. This
launcher's binding of camoucore.launcher.gpudisplay, and Chromium's GPU
switches."""

from typing import Tuple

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
xorg_config = VIRTUAL_GPU.xorg_config
config_name = VIRTUAL_GPU.config_name
setup_command = VIRTUAL_GPU.setup_command
setup_script = VIRTUAL_GPU.setup_script

# Switches that put Chromium on the real GPU behind this display; the caller's
# own switches win.
#
# Chromium blocklists aggressively, and on a headless Xorg with no display
# manager it often decides the driver is untrusted and falls back to
# SwiftShader. The launch still succeeds and WebGL still works, which is why
# require_gpu checks the DRM usage instead of trusting the launch.
#
# --use-gl=angle --use-angle=gl pins ANGLE to the desktop GL backend, which is
# what Chrome on Linux uses; left to choose, it can land on the Vulkan backend.
#
# 2D canvas stays on the CPU. Accelerated 2D canvas antialiases through
# whichever ANGLE backend the host has, which is visible in the pixels and
# cannot agree with a Windows identity (Direct3D 11); the CPU rasterizer is
# the same on every backend. WebGL, WebGPU and compositing keep the GPU.
GPU_SWITCHES: Tuple[str, ...] = (
    '--ignore-gpu-blocklist',
    '--enable-gpu-rasterization',
    '--enable-zero-copy',
    '--use-gl=angle',
    '--use-angle=gl',
    '--disable-accelerated-2d-canvas',
)


class GpuDisplay(_core.GpuDisplay):
    __doc__ = _core.GpuDisplay.__doc__
    virtual_gpu = VIRTUAL_GPU
