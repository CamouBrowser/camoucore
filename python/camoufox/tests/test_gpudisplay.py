"""
Tests for camoufox.gpudisplay (headless='virtual-gpu') that need no GPU and go
through this launcher: its CLI, the launch's display, environment and
prefs, the identity's GPU probe, and the launch kept or failed on the
GPU proof. The display itself is camoucore's (core/tests/test_gpudisplay.py).

The real display is browser/tests/native/test_gpu_display.py.

Mirrors typescript/camoufox/tests/gpudisplay.test.ts.
"""

import sys
import warnings
from unittest import mock

import pytest

from camoucore.camoufox import gpudisplay, host_rendering, sync_api, utils
from camoucore.camoufox._warnings import LeakWarning
from camoucore.camoufox.exceptions import GpuSoftwareFallback
from camoucore.camoufox.gpudisplay import (
    GPU_PREFS,
    GpuDevice,
    GpuDisplay,
    xorg_config,
)
from camoucore.launcher import gpudisplay as core_gpudisplay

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
AMD = GpuDevice(
    pci_address='0000:6f:00.0',
    render_node='/dev/dri/renderD128',
    card_node='/dev/dri/card0',
    vendor_id='0x1002',
    device_id='0x744c',
    kernel_driver='amdgpu',
)
AMD_IGPU = GpuDevice(
    pci_address='0000:70:00.0',
    render_node='/dev/dri/renderD130',
    card_node='/dev/dri/card3',
    vendor_id='0x1002',
    device_id='0x13c0',
    kernel_driver='amdgpu',
)
HOST = [NVIDIA, AMD, AMD_IGPU]


class TestCli:
    @pytest.fixture(autouse=True)
    def host(self, monkeypatch):
        monkeypatch.setattr(core_gpudisplay, 'enumerate_gpus', lambda: HOST)

    def test_gpu_xorg_config_prints_the_config(self, capsys):
        from camoucore.camoufox.__main__ import cli

        with pytest.raises(SystemExit) as exit:
            cli(['gpu-xorg-config', '01:00.0'])
        assert exit.value.code == 0
        assert capsys.readouterr().out == xorg_config(NVIDIA)

    def test_gpu_setup_prints_the_script(self, capsys):
        from camoucore.camoufox.__main__ import cli

        with pytest.raises(SystemExit) as exit:
            cli(['gpu-setup', '01:00.0'])
        assert exit.value.code == 0
        assert capsys.readouterr().out == gpudisplay.setup_script(NVIDIA)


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
            utils, 'launch_path', lambda **kw: '/nonexistent/camoufox'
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
            utils, 'launch_path', lambda **kw: '/nonexistent/camoufox'
        ):
            options = utils.launch_options(os='linux', headless=False, i_know_what_im_doing=True, **kwargs)

        assert probes == [(':77', GPU_PREFS)]
        prefs = options['firefox_user_prefs']
        assert not host_rendering.has_canvas_placeholder(prefs)

    def test_the_probe_reads_with_the_launch_rendering_prefs_only(self, monkeypatch):
        calls = []
        monkeypatch.setattr(host_rendering, '_host_gpu', lambda *args: calls.append(args))
        host_rendering.host_gpu('/x/camoufox', False, {'DISPLAY': ':77'}, {**GPU_PREFS, 'intl.locale.requested': 'en-US'})

        assert calls == [('/x/camoufox', False, (('DISPLAY', ':77'),), tuple(sorted(GPU_PREFS.items())))]

    def test_a_failed_launch_tears_the_display_down(self, monkeypatch):
        display = mock.Mock()
        monkeypatch.setattr(sync_api, 'start_virtual_display', lambda headless, debug, kwargs: (display, False))
        monkeypatch.setattr(sync_api, 'launch_options', mock.Mock(side_effect=RuntimeError('boom')))

        with pytest.raises(RuntimeError, match='boom'):
            sync_api.NewBrowser(mock.Mock(), headless='virtual-gpu')
        display.kill.assert_called_once()


class FakePage:
    def __init__(self):
        self.url = None
        self.closed = False

    def goto(self, url):
        self.url = url

    def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self):
        self.page = FakePage()
        self.closed = False

    def new_page(self):
        return self.page

    def close(self):
        self.closed = True


class TestGpuProof:
    def test_a_browser_that_opened_the_gpu_is_kept(self, monkeypatch):
        display = GpuDisplay(NVIDIA)
        monkeypatch.setattr(display, 'wait_for_gpu', lambda: True)
        browser = FakeBrowser()

        assert utils.sync_attach_vd(browser, display) is browser
        assert browser.page.url == gpudisplay.PROBE_PAGE and browser.page.closed
        assert not browser.closed

    def test_a_browser_in_software_is_closed_and_the_launch_fails(self, monkeypatch):
        display = GpuDisplay(NVIDIA)
        monkeypatch.setattr(display, 'wait_for_gpu', lambda: False)
        kill = mock.Mock()
        monkeypatch.setattr(display, 'kill', kill)
        browser = FakeBrowser()

        with pytest.raises(GpuSoftwareFallback):
            utils.sync_attach_vd(browser, display)
        assert browser.closed
        kill.assert_called()

    def test_require_gpu_false_warns_instead(self, monkeypatch):
        display = GpuDisplay(NVIDIA, require_gpu=False)
        monkeypatch.setattr(display, 'wait_for_gpu', lambda: False)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            utils.sync_attach_vd(FakeBrowser(), display)
        assert any(issubclass(w.category, LeakWarning) and 'software' in str(w.message) for w in caught)
