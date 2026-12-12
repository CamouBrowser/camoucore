"""
Reading what the host's GPU reports through a launcher's browser: the probe
runs the launcher's own host_rendering module in a child interpreter, which
launches the binary once with no identity applied and reads WebGL's vendor and
renderer.
"""

import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..host import OS_NAME
from ..product import Product

Gpu = Tuple[str, str]

# A display that accepts TCP but never completes the X handshake leaves the
# browser's GL initialization inside getContext() forever, which used to block
# every launch; the probe is given this long. A slow or loaded machine has
# needed nearly all of it (28.6 s, camoucore#30), so <NAME>_GPU_PROBE_TIMEOUT_S
# overrides it.
HOST_GPU_PROBE_TIMEOUT_S = 30.0
HOST_GPU_PROBE_TIMEOUT_KEY = 'GPU_PROBE_TIMEOUT_S'


def probe_timeout(product: Product, default: float = HOST_GPU_PROBE_TIMEOUT_S) -> float:
    """How many seconds the launcher's probe is given: `default`, or what
    <NAME>_GPU_PROBE_TIMEOUT_S says."""
    name = product.env_var(HOST_GPU_PROBE_TIMEOUT_KEY)
    value = (os.environ.get(name) or '').strip()
    if not value:
        return default
    try:
        seconds = float(value)
    except ValueError:
        seconds = math.nan
    if not (math.isfinite(seconds) and seconds > 0):
        raise ValueError(f'{name} must be a number of seconds above 0, not {value!r}.')
    return seconds


def probe_timeout_message(product: Product, timeout: float, executable_path: str, env: Dict[str, Any]) -> str:
    """What a probe that ran out of time tells the caller to look at."""
    display = env.get('DISPLAY') if OS_NAME == 'lin' else None
    message = f'Host GPU probe timed out after {timeout:g} s while launching {executable_path}'
    if display:
        message += f' (DISPLAY={display})'
    message += '. The browser did not answer the WebGL probe. '
    if display:
        message += 'Check that the display accepts X connections. '
    return message + (
        f'On a slow or loaded machine, set {product.env_var(HOST_GPU_PROBE_TIMEOUT_KEY)} '
        'to the seconds the probe may take.'
    )


def probe_host_gpu(product: Product, module: str, request: Dict[str, Any], timeout: float) -> Optional[Gpu]:
    """Run `python -m <module>`, the launcher's host_rendering, on `request`
    (its executable_path, headless, env and the engine's own rendering
    options), and return the GPU it read. It has `timeout` seconds, or what
    <NAME>_GPU_PROBE_TIMEOUT_S says; the child gets the number as the
    request's `timeout`, for the browser launch it makes."""
    timeout = probe_timeout(product, timeout)
    # The probe runs in its own interpreter: the sync API refuses to start
    # inside a running asyncio loop, which is where an async launch calls
    # launch_options from, and a hung probe has to be stoppable, which a thread
    # is not. Terminating the child closes its pipe to the Playwright driver,
    # which then shuts the browser down. The child imports this same package:
    # PYTHONPATH names the directory holding camoucore when it is installed
    # there; an editable install maps it in the child's interpreter as here.
    child_env = dict(os.environ)
    holder = Path(__file__).resolve().parents[2]
    if (holder / 'camoucore').is_dir():
        child_env['PYTHONPATH'] = os.pathsep.join(filter(None, (str(holder), child_env.get('PYTHONPATH'))))
    child = subprocess.Popen(
        [sys.executable, '-m', module],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env,
        text=True,
    )
    executable_path = request['executable_path']
    deadline = time.monotonic() + timeout
    try:
        out, err = child.communicate(json.dumps({**request, 'timeout': timeout}), timeout=timeout)
        # The child's launch has the same seconds on a clock started later, so
        # a failure this late is that launch running out of them.
        timed_out = child.returncode != 0 and time.monotonic() >= deadline
    except subprocess.TimeoutExpired:
        child.terminate()
        child.communicate()
        timed_out = True
    if timed_out:
        raise TimeoutError(probe_timeout_message(product, timeout, executable_path, request['env']))
    if child.returncode != 0:
        raise RuntimeError(f'Host GPU probe failed while launching {executable_path}:\n{err.strip()}')
    gpu = json.loads(out)
    return (gpu[0], gpu[1]) if gpu else None
