"""
Tests for camoucat.gpudisplay (headless='virtual-gpu') that need no GPU and go
through this launcher: the launch's display, environment and
prefs, and the identity's GPU probe. The display, and the launch kept or failed on
the GPU proof, are camoucore's (core/tests/test_gpudisplay.py).

The real display is browser/tests/native/test_gpu_display.py.

Mirrors typescript/camoucat/tests/gpudisplay.test.ts.
"""

import sys
from unittest import mock

import pytest

from camoucore.camoucat import gpudisplay, host_rendering, sync_api, utils
from camoucore.camoucat.gpudisplay import (
    GPU_PREFS,
    GpuDevice,
    GpuDisplay,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="virtual-gpu is Linux-only")

NVIDIA = GpuDevice(
    pci_address='0000:01:00.0',
    render_node='/dev/dri/renderD129',
    card_node='/dev/dri/card1',
    vendor_id='0x10de',
    device_id='0x2c02',
    kernel_driver='nvidia',
    nvidia_node='/dev/nvidia0',
)


class TestLaunch:
    @pytest.fixture
    def started(self, monkeypatch):
        monkeypatch.setattr(utils, 'select_gpu', lambda selector: NVIDIA)
        monkeypatch.setattr(GpuDisplay, 'get', lambda self: ':77')

    def test_points_the_launch_at_the_display_with_the_gpu_prefs(self, started):
        kwargs = {'gpu': '01:00.0', 'firefox_user_prefs': {'gfx.webrender.all': False}}
        display, headless = utils.start_virtual_display('virtual-gpu', False, kwargs)

        assert isinstance(display, GpuDisplay) and display.require_gpu
        assert headless is False
        assert kwargs == {
            'virtual_display': ':77',
            # The caller's prefs win.
            'firefox_user_prefs': {**GPU_PREFS, 'gfx.webrender.all': False},
        }

    def test_require_gpu_false_only_warns(self, started):
        display, _ = utils.start_virtual_display('virtual-gpu', False, {'require_gpu': False})
        assert not display.require_gpu

    @pytest.mark.parametrize('option', ['gpu', 'require_gpu'])
    def test_gpu_options_without_virtual_gpu_are_refused(self, option):
        with pytest.raises(ValueError, match="virtual-gpu"):
            utils.start_virtual_display('virtual', False, {option: '0'})

    def test_the_browser_gets_only_x11_settings_no_gpu_overrides(self, started):
        kwargs = {'gpu': '0'}
        utils.start_virtual_display('virtual-gpu', False, kwargs)
        with mock.patch.object(utils, 'installed_verstr', lambda: '150.0.2'), mock.patch.object(
            utils, 'launch_path', lambda **kw: '/nonexistent/camoucat'
        ):
            env = utils.launch_options(headless=False, i_know_what_im_doing=True, env={}, **kwargs)['env']

        assert env['DISPLAY'] == ':77'
        overrides = [
            key for key in env
            if key.startswith(('MESA_', '__GLX_', 'LIBGL_', 'DRI_PRIME', '__NV_'))
        ]
        assert overrides == []

    def test_the_identity_probes_the_gpu_display_with_its_prefs(self, started):
        """The identity claims the GPU Firefox reports on the GPU display, not
        the one the desktop renders on."""
        probes = []

        def probe(executable_path, headless, env, prefs):
            probes.append((env.get('DISPLAY'), {k: prefs.get(k) for k in GPU_PREFS}))
            return ('NVIDIA Corporation', 'NVIDIA GeForce GTX 980, or similar')

        kwargs = {'gpu': '0'}
        utils.start_virtual_display('virtual-gpu', False, kwargs)
        with mock.patch.object(utils, '_host_os_key', lambda: 'lin'), mock.patch.object(
            utils, 'host_gpu', probe
        ), mock.patch.object(utils, 'installed_verstr', lambda: '150.0.2'), mock.patch.object(
            utils, 'launch_path', lambda **kw: '/nonexistent/camoucat'
        ):
            options = utils.launch_options(os='linux', headless=False, i_know_what_im_doing=True, **kwargs)

        assert probes == [(':77', GPU_PREFS)]
        prefs = options['firefox_user_prefs']
        assert not host_rendering.has_canvas_placeholder(prefs)

    def test_the_probe_reads_with_the_launch_rendering_prefs_only(self, monkeypatch):
        calls = []
        monkeypatch.setattr(host_rendering, '_host_gpu', lambda *args: calls.append(args))
        host_rendering.host_gpu('/x/camoucat', False, {'DISPLAY': ':77'}, {**GPU_PREFS, 'intl.locale.requested': 'en-US'})

        assert calls == [('/x/camoucat', False, (('DISPLAY', ':77'),), tuple(sorted(GPU_PREFS.items())))]

    def test_a_failed_launch_tears_the_display_down(self, monkeypatch):
        display = mock.Mock()
        monkeypatch.setattr(sync_api, 'start_virtual_display', lambda headless, debug, kwargs: (display, False))
        monkeypatch.setattr(sync_api, 'launch_options', mock.Mock(side_effect=RuntimeError('boom')))

        with pytest.raises(RuntimeError, match='boom'):
            sync_api.NewBrowser(mock.Mock(), headless='virtual-gpu')
        display.kill.assert_called_once()




class TestHeadlessGpu:
    """headless=True on Linux with no display draws with a GPU, as a desktop does."""

    @pytest.fixture(autouse=True)
    def linux(self, monkeypatch):
        monkeypatch.setattr(utils, '_host_os_key', lambda: 'lin')

    def test_the_named_card_is_handed_to_the_browser(self, monkeypatch):
        picked = []
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: picked.append(gpu) or '/dev/dri/renderD129')
        kwargs = {'gpu': '01:00.0', 'env': {'HOME': '/home/u'}}
        display, headless = utils.start_virtual_display(True, False, kwargs)

        assert (display, headless, picked) == (None, True, ['01:00.0'])
        assert kwargs == {'env': {'HOME': '/home/u', utils.HEADLESS_RENDER_NODE_ENV: '/dev/dri/renderD129'}}

    def test_software_sets_nothing(self, monkeypatch):
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: None)
        kwargs = {'gpu': 'software', 'env': {}}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': {}}

    @pytest.mark.parametrize('display', [{'DISPLAY': ':0'}, {'WAYLAND_DISPLAY': 'wayland-0'}])
    def test_a_headless_launch_with_a_display_uses_its_gl(self, monkeypatch, display):
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: pytest.fail('picked a GPU'))
        kwargs = {'env': dict(display)}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': display}

    def test_other_hosts_are_left_alone(self, monkeypatch):
        monkeypatch.setattr(utils, '_host_os_key', lambda: 'win')
        monkeypatch.setattr(utils, 'headless_render_node', lambda gpu: pytest.fail('picked a GPU'))
        kwargs = {'env': {}}
        utils.start_virtual_display(True, False, kwargs)
        assert kwargs == {'env': {}}

    def test_require_gpu_is_refused(self):
        with pytest.raises(ValueError, match='require_gpu'):
            utils.start_virtual_display(True, False, {'require_gpu': True, 'env': {}})
