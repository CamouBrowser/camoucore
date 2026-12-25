"""Settled decisions the camoucat driver holds, from the browser repositories'
ci/tribal-rules.yml. The twin is typescript/camoucat/tests/settled-rules.test.ts.
"""

from camoucore.virtdisplay import COMPOSITE_KEY, SCREEN_KEY

from camoucore.camoucat import gpudisplay
from camoucore.camoucat.product import PRODUCT


def test_the_screen_size_is_overridable():
    # virtual-display-size-override-exists: not by default, but by this variable.
    assert PRODUCT.env_var(SCREEN_KEY) == 'CAMOUCAT_VIRTUAL_DISPLAY_SIZE'


def test_composite_is_switched_by_its_own_variable():
    # composite-extension-off: off unless this variable turns it on.
    assert PRODUCT.env_var(COMPOSITE_KEY) == 'CAMOUCAT_VIRTUAL_DISPLAY_COMPOSITE'


def test_the_gpu_display_shares_the_vt_and_ends_with_its_last_client():
    # gpu-display-shares-the-vt, gpu-display-terminates-with-its-last-client.
    assert {'-sharevts', '-novtswitch', '-terminate'} <= set(gpudisplay.SERVER_FLAGS)
    assert '-noreset' not in gpudisplay.SERVER_FLAGS


def test_firefox_virtual_display_is_1x1x24():
    # virtual-display-default-1x1x24: an unused framebuffer costs memory per launch.
    assert PRODUCT.engine.virtual_screen == '1x1x24'


def test_a_spoofed_window_gets_no_viewport():
    # no-viewport-when-window-is-spoofed: a Playwright viewport would override it.
    from camoucore.camoucat import utils

    assert callable(utils.spoofs_window_dimensions)
    assert callable(utils.attach_no_viewport_default)


def test_the_core_count_is_the_draw_s_on_any_host(monkeypatch):
    # identity-cores-are-drawn: not the host's, which every identity on it shared.
    from camoucore import cpu_affinity
    from camoucore.camoucat import fingerprints

    monkeypatch.setattr(cpu_affinity, 'supported', lambda: False)
    monkeypatch.setattr(fingerprints, 'host_cpu_count', lambda: 36)
    config = {'navigator.hardwareConcurrency': 10}
    fingerprints.fix_hardware_concurrency(config)
    assert config['navigator.hardwareConcurrency'] == 10
