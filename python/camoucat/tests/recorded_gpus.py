"""GPUs the installed BrowserForge model records for the Firefox the tests launch.

Tests that need an Intel Mac take one from the data rather than naming fpgen's
strings: a model trained on human recordings only holds a GPU that enough of
them reported (k-anonymity), and before ANGLE_METAL_FROM no Intel Mac has yet.
"""

from typing import Optional, Tuple

import pytest

from camoucore.camoucat import coherence, webgl

# What test_identity_salt.host() reports as the installed build.
TEST_FIREFOX = "150"


def intel_mac_gpus(version: str = TEST_FIREFOX) -> Tuple[Tuple[str, str], ...]:
    with coherence.firefox_release(version):
        return tuple(sorted(
            (vendor, renderer) for vendor, renderer in webgl.firefox_gpus("mac")
            if coherence.gpu_fits_os(renderer, "mac") and "Apple M" not in renderer
        ))


def intel_mac_gpu(version: str = TEST_FIREFOX) -> Tuple[str, str]:
    """A recorded Intel Mac GPU (vendor, renderer), or skip the test."""
    gpus = intel_mac_gpus(version)
    if not gpus:
        pytest.skip(f"the model records no Intel Mac GPU for Firefox {version}")
    return next((gpu for gpu in gpus if "Intel" in gpu[1]), gpus[0])


def firefox_gpus(target_os: str, version: str = TEST_FIREFOX) -> Optional[frozenset]:
    with coherence.firefox_release(version):
        return webgl.firefox_gpus(target_os)
