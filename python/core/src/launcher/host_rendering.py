"""
Reading what the host's GPU reports through a launcher's browser: the probe
runs the launcher's own host_rendering module in a child interpreter, which
launches the binary once with no identity applied and reads WebGL's vendor and
renderer.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

Gpu = Tuple[str, str]

# A display that accepts TCP but never completes the X handshake leaves the
# browser's GL initialization inside getContext() forever, which used to block
# every launch; the probe is given this long.
HOST_GPU_PROBE_TIMEOUT_S = 30.0


def probe_host_gpu(module: str, request: Dict[str, Any], timeout: float) -> Optional[Gpu]:
    """Run `python -m <module>`, the launcher's host_rendering, on `request`
    (its executable_path, headless, env and the engine's own rendering
    options), and return the GPU it read."""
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
    try:
        out, err = child.communicate(json.dumps(request), timeout=timeout)
    except subprocess.TimeoutExpired:
        child.terminate()
        child.communicate()
        display = request['env'].get('DISPLAY')
        context = f' (DISPLAY={display})' if display else ''
        raise TimeoutError(
            f'Host GPU probe timed out after {timeout:g} s '
            f'while launching {executable_path}{context}. The browser did not '
            'answer the WebGL probe; check that the display accepts X connections.'
        ) from None
    if child.returncode != 0:
        raise RuntimeError(f'Host GPU probe failed while launching {executable_path}:\n{err.strip()}')
    gpu = json.loads(out)
    return (gpu[0], gpu[1]) if gpu else None
