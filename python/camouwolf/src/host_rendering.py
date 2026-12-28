"""What this machine's own GPU reports through the browser.

Camouwolf's identity names its GPU in webGl:vendor / webGl:renderer, which the
browser reports whatever the host renders on. Canvas pixels are still the
host's, so on the host's OS a launch claims this GPU where fpgen recorded it,
and farbles the canvas otherwise (utils.draw_identity). The probe also answers
a caller choosing between headless modes: does this display render on
hardware, or on SwiftShader?

    from .host_rendering import host_gpu, renders_on_hardware
    gpu = host_gpu(executable_path, headless=True, env=os.environ, args=())
"""

import json
import sys
import threading
from functools import lru_cache
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from camoucore.launcher.host_rendering import (  # noqa: F401 -- part of this module's API
    HOST_GPU_PROBE_TIMEOUT_S,
    Gpu,
    probe_host_gpu,
)

from .fingerprints import is_software_renderer
from .product import PRODUCT

# What the launcher adds to the environment, which the probe leaves out: it
# reads the device, not an identity's claim about it.
_LAUNCHER_ENV = ('CAMOU_', 'CAMOUWOLF_UCRT_MATH', 'FONTCONFIG_FILE')

_ONE_PROBE = threading.Lock()

_READ_GPU = """() => {
  const gl = document.createElement('canvas').getContext('webgl');
  const ext = gl && gl.getExtension('WEBGL_debug_renderer_info');
  if (!ext) return null;
  return [gl.getParameter(ext.UNMASKED_VENDOR_WEBGL), gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)];
}"""


def host_gpu(
    executable_path: str, headless: bool, env: Mapping[str, Any], args: Sequence[str] = ()
) -> Optional[Gpu]:
    """The (vendor, renderer) the browser reports on this machine with no
    identity applied, or None without WebGL.

    Read under the given display and switches: headless, Xvfb, a GPU display
    and a real display can each render on a different device, and so can a
    launch with gpudisplay.GPU_SWITCHES. The strings are ANGLE's.
    """
    # lru_cache does not hold back a second caller while the first still computes: browsers opened
    # at the same time would each start a probe, and slow one another down past its time limit.
    with _ONE_PROBE:
        return _host_gpu(
            str(executable_path),
            bool(headless),
            tuple(sorted((k, str(v)) for k, v in env.items() if not k.startswith(_LAUNCHER_ENV))),
            tuple(args),
        )


@lru_cache(maxsize=None)
def _host_gpu(
    executable_path: str,
    headless: bool,
    env: Tuple[Tuple[str, str], ...],
    args: Tuple[str, ...],
) -> Optional[Gpu]:
    request = {'executable_path': executable_path, 'headless': headless, 'env': dict(env), 'args': list(args)}
    return probe_host_gpu(PRODUCT, __name__, request, HOST_GPU_PROBE_TIMEOUT_S)


def _read_host_gpu(
    executable_path: str,
    headless: bool,
    env: Dict[str, str],
    args: List[str],
    timeout: float,
) -> Optional[List[str]]:
    """Launch the binary once, given `timeout` seconds to start, and read its
    WebGL vendor and renderer."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=executable_path,
            headless=headless,
            env=env,
            args=args,
            # Playwright's own 30 s would end a probe that was given longer.
            timeout=timeout * 1000,
        )
        try:
            return browser.new_page().evaluate(_READ_GPU)
        finally:
            browser.close()


def renders_on_hardware(gpu: Optional[Gpu]) -> bool:
    """Whether the host's canvas and WebGL come from a GPU, not a software rasterizer."""
    return gpu is not None and not is_software_renderer(gpu[1])


if __name__ == '__main__':
    # _host_gpu's child: reads its request from stdin, writes the GPU as JSON.
    request = json.load(sys.stdin)
    json.dump(_read_host_gpu(**request), sys.stdout)
