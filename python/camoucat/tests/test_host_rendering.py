"""The canvas renders on the host: an identity on the host's OS that names no
GPU keeps the browser's own (native: nothing probed, nothing written), and
any other gets the canvas placeholder.

Run with:
    cd python && python -m pytest tests/test_host_rendering.py -v
"""

import json
import re
import warnings
from contextlib import contextmanager
from unittest import mock

import pytest

from camoucore.camoucat import host_rendering, sync_api, utils
from camoucore.camoucat._warnings import LeakWarning
from camoucore.camoucat.host_rendering import (
    BASELINE_OVERRIDES_PREF,
    CANVAS_PLACEHOLDER_TARGETS,
    FEATURE_BLOCKED_DEVICE,
    WEBGPU_BLOCKLIST_PREF,
    has_canvas_placeholder,
    set_webgpu,
)
from recorded_gpus import intel_mac_gpu

HOST_GPU = ("AMD", "Radeon HD 3200 Graphics, or similar")
OTHER_GPU = ("NVIDIA Corporation", "NVIDIA GeForce GTX 980, or similar")
WINDOWS_GPU = ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar")


@contextmanager
def on_host(os_key="lin"):
    """A host of `os_key`. Nothing launches a browser to read its GPU."""
    with mock.patch.object(utils, "_host_os_key", lambda: os_key), mock.patch.object(
        utils, "has_display", lambda env: False
    ), mock.patch.object(utils, "installed_verstr", lambda: "150.0.2"), mock.patch.object(
        utils, "launch_path", lambda **kwargs: "/nonexistent/camoucat"
    ):
        yield


def launch(**kwargs):
    kwargs.setdefault("i_know_what_im_doing", True)
    options = utils.launch_options(**kwargs)
    env = options["env"]
    chunks = sorted(
        (int(k.rsplit("_", 1)[1]), v) for k, v in env.items() if k.startswith("CAMOU_CONFIG_")
    )
    config = json.loads("".join(chunk for _, chunk in chunks))
    return options, config


def placeholder(options):
    return has_canvas_placeholder(options["firefox_user_prefs"])


def webgpu(options):
    """(navigator.gpu exposed, requestAdapter() blocked) for these launch options."""
    prefs = options["firefox_user_prefs"]
    return prefs.get("dom.webgpu.enabled"), prefs.get(WEBGPU_BLOCKLIST_PREF) == FEATURE_BLOCKED_DEVICE


def test_the_launcher_has_no_gpu_probe():
    assert not hasattr(utils, "host_gpu")
    assert not hasattr(host_rendering, "host_gpu")


class TestHostOs:
    @pytest.mark.parametrize("os_name, os_key", [("linux", "lin"), ("windows", "win"), ("macos", "mac")])
    def test_an_identity_on_the_host_os_is_native(self, os_name, os_key):
        with on_host(os_key):
            options, config = launch(os=os_name)

        prefs = options["firefox_user_prefs"]
        assert not [key for key in config if key.startswith("webGl")]
        assert not placeholder(options)
        # WebGL, WebGPU and the CPU are the browser's own, as in stock Firefox.
        assert "webgl.force-enabled" not in prefs and "webgl.enable-webgl2" not in prefs
        assert "dom.webgpu.enabled" not in prefs and WEBGPU_BLOCKLIST_PREF not in prefs
        assert "cpu:arch" not in config and "cpu:manufacturer" not in config
        assert prefs.get("general.cpu_identity", 0) == 0

    def test_a_named_cpu_is_still_claimed(self):
        with on_host():
            _, config = launch(os="linux", cpu={"arch": "x86", "manufacturer": "amd"})

        assert config["cpu:manufacturer"] == "amd"

    def test_a_native_identity_needs_no_warning(self):
        with on_host(), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            launch(os="linux", i_know_what_im_doing=False)

        assert not any("canvas_noise" in str(w.message) for w in caught)

    @pytest.mark.parametrize(
        "named",
        [
            {"webgl_config": OTHER_GPU},
            {"config": {"webGl:vendor": OTHER_GPU[0], "webGl:renderer": OTHER_GPU[1]}},
            # The host's own GPU is not read, so naming it is naming a GPU.
            {"webgl_config": HOST_GPU},
        ],
    )
    def test_a_named_gpu_is_kept_and_covers_the_canvas(self, named):
        with on_host():
            options, config = launch(os="linux", **named)

        gpu = named.get("webgl_config") or OTHER_GPU
        assert (config["webGl:vendor"], config["webGl:renderer"]) == gpu
        assert placeholder(options)

    def test_a_named_gpu_stays_uncovered_on_request(self):
        with on_host():
            options, _ = launch(os="linux", webgl_config=OTHER_GPU, canvas_noise=False)

        assert not placeholder(options)

    def test_noise_on_request_covers_the_canvas_and_draws_a_gpu(self):
        with on_host():
            options, config = launch(os="linux", canvas_noise=True)

        assert placeholder(options)
        assert config["webGl:vendor"] and config["webGl:renderer"]

    def test_blocked_webgl_stays_blocked(self):
        with on_host():
            options, config = launch(os="linux", block_webgl=True)

        assert options["firefox_user_prefs"]["webgl.disabled"] is True
        assert not [key for key in config if key.startswith("webGl")]
        assert not placeholder(options)


class TestPlanRendering:
    @pytest.mark.parametrize(
        "target_os, canvas_noise, named, planned",
        [
            ("lin", None, None, (False, True)),
            ("lin", False, None, (False, True)),
            ("lin", True, None, (True, False)),
            ("lin", None, OTHER_GPU, (True, False)),
            ("lin", False, OTHER_GPU, (False, False)),
            ("win", None, None, (True, False)),
            ("win", False, None, (False, False)),
        ],
    )
    def test_the_plan(self, target_os, canvas_noise, named, planned):
        with mock.patch.object(utils, "_host_os_key", lambda: "lin"):
            assert utils.plan_rendering(target_os, canvas_noise, named) == planned


class TestAnotherOs:
    def test_the_canvas_is_covered(self):
        with on_host():
            options, config = launch(os="windows")

        assert placeholder(options)
        assert config["webGl:vendor"] and config["webGl:renderer"]

    def test_covering_the_canvas_warns(self):
        with on_host(), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            launch(canvas_noise=True, i_know_what_im_doing=False)

        said = [str(w.message) for w in caught if issubclass(w.category, LeakWarning)]
        # The claimed WebGL limits are not backed by the host either (camoucore#12).
        assert any("canvas_noise=False" in text and "WebGL limits" in text for text in said)

    def test_it_can_be_turned_off(self):
        with on_host():
            options, _ = launch(os="windows", canvas_noise=False)

        assert not placeholder(options)

    def test_caller_overrides_are_kept(self):
        with on_host():
            options, _ = launch(
                os="windows", firefox_user_prefs={BASELINE_OVERRIDES_PREF: "-MaxTouchPointsCollapse"}
            )

        assert options["firefox_user_prefs"][BASELINE_OVERRIDES_PREF] == ",".join(
            ("-MaxTouchPointsCollapse", *CANVAS_PLACEHOLDER_TARGETS)
        )


class TestWebGpu:
    """navigator.gpu where Firefox on the claimed device has it, with no
    adapter behind a claimed GPU; a native identity keeps the browser's own."""

    def test_windows_on_another_host_has_no_adapter(self):
        with on_host():
            options, _ = launch(os="windows")

        assert webgpu(options) == (True, True)

    def test_a_named_gpu_on_the_host_os_has_no_adapter(self):
        with on_host("win"):
            options, _ = launch(os="windows", webgl_config=WINDOWS_GPU)

        assert webgpu(options) == (True, True)

    def test_a_native_windows_identity_keeps_the_browsers_adapter(self):
        with on_host("win"):
            options, _ = launch(os="windows")

        assert webgpu(options) == (None, False)

    def test_caller_prefs_are_kept(self):
        with on_host():
            options, _ = launch(os="windows", firefox_user_prefs={"dom.webgpu.enabled": False})

        assert webgpu(options) == (False, False)

    def test_a_caller_pref_set_to_none_is_kept(self):
        prefs = {"dom.webgpu.enabled": True, WEBGPU_BLOCKLIST_PREF: None}
        set_webgpu(prefs, "win", WINDOWS_GPU)

        assert prefs[WEBGPU_BLOCKLIST_PREF] is None

    def test_linux_has_no_navigator_gpu(self):
        with on_host("win"):
            options, _ = launch(os="linux")

        assert webgpu(options) == (False, False)

    @pytest.mark.parametrize("gpu, exposed", [(("Apple", "Apple M1, or similar"), True), ("intel", False)])
    def test_macos_has_navigator_gpu_on_apple_silicon_only(self, gpu, exposed):
        if gpu == "intel":
            gpu = intel_mac_gpu()
        with on_host():
            options, _ = launch(os="macos", webgl_config=gpu)

        assert webgpu(options) == (exposed, exposed)


def browser_on_host():
    browser = mock.MagicMock()
    browser.version = "150.0.2"
    browser._camoucat_host_identity = "lin"
    return browser


class TestContextsOfAHostBrowser:
    def test_a_context_claims_the_host_os_and_no_gpu(self):
        browser = browser_on_host()
        sync_api.NewContext(browser)

        script = browser.new_context.return_value.add_init_script.call_args.args[0]
        assert 'setNavigatorPlatform("Linux' in script
        assert "setWebGLRenderer" not in script and "setWebGLVendor" not in script

    def test_another_os_raises(self):
        with pytest.raises(ValueError, match="canvas_noise=True"):
            sync_api.NewContext(browser_on_host(), os="windows")

    def test_a_preset_with_a_gpu_raises(self):
        preset = {
            "navigator": {"platform": "Linux x86_64"},
            "webgl": {"unmaskedVendor": OTHER_GPU[0], "unmaskedRenderer": OTHER_GPU[1]},
        }
        with pytest.raises(ValueError, match="canvas_noise=True"):
            sync_api.NewContext(browser_on_host(), preset=preset)

    def test_a_context_of_a_noised_browser_draws_a_gpu(self):
        browser = browser_on_host()
        browser._camoucat_host_identity = None
        sync_api.NewContext(browser)

        script = browser.new_context.return_value.add_init_script.call_args.args[0]
        assert re.search(r'setWebGLRenderer\("[^"]+"\)', script)


class TestHostIdentity:
    def attach(self, noised, canvas_noise):
        prefs = {}
        if noised:
            prefs[BASELINE_OVERRIDES_PREF] = ",".join(CANVAS_PLACEHOLDER_TARGETS)
        options = {"executable_path": "/nonexistent/camoucat", "headless": True, "env": {}, "firefox_user_prefs": prefs}
        with mock.patch.object(utils, "_host_os_key", lambda: "lin"):
            return utils.host_identity(options, canvas_noise)

    def test_a_browser_without_noise_records_the_host(self):
        assert self.attach(False, None) == "lin"

    def test_a_noised_browser_records_nothing(self):
        assert self.attach(True, None) is None

    @pytest.mark.parametrize("canvas_noise", [False, True])
    def test_a_callers_explicit_choice_records_nothing(self, canvas_noise):
        assert self.attach(False, canvas_noise) is None
