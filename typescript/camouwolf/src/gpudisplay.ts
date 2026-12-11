/**
 * headless="virtual-gpu": a headless Xorg server pinned to one GPU. This
 * launcher's binding of core/src/launcher/gpudisplay.ts, and Chromium's GPU switches.
 *
 * TypeScript twin of python/camouwolf/src/gpudisplay.py.
 */
import {
	GpuDisplay as CoreGpuDisplay,
	VirtualGpu,
} from "../../core/src/launcher/gpudisplay.js";
import { PRODUCT } from "./product.js";
import { loadWarnings } from "./warnings.js";

export {
	busId,
	describeGpu,
	drewOnGpu,
	drmNodes,
	enumerateGpus,
	GPU_SCREEN,
	GPU_WAIT_S,
	type GpuDevice,
	gpuVendor,
	PROBE_PAGE,
	proveGpu,
	SERVER_FLAGS,
	SYSTEM_CONFIG_DIR,
	setupProblems,
	VirtualGpu,
	XORG_WRAPPERS,
	XWRAPPER_CONFIG,
	XWRAPPER_SETTINGS,
	xorgDriver,
} from "../../core/src/launcher/gpudisplay.js";

export const VIRTUAL_GPU = new VirtualGpu(PRODUCT, () => loadWarnings());

/** Names the card when the `gpu` launch option is not given. */
export const GPU_ENV_VAR = VIRTUAL_GPU.gpuEnvVar;
export const GPU_WAIT_ENV_VAR = VIRTUAL_GPU.gpuWaitEnvVar;

export const { selectGpu, xorgConfig, configName, setupCommand, setupScript } =
	VIRTUAL_GPU;

/**
 * Switches that put Chromium on the real GPU behind this display; the caller's
 * own switches win.
 *
 * Chromium blocklists aggressively, and on a headless Xorg with no display
 * manager it often decides the driver is untrusted and falls back to
 * SwiftShader. The launch still succeeds and WebGL still works, which is why
 * require_gpu checks the DRM usage instead of trusting the launch.
 *
 * --use-gl=angle --use-angle=gl pins ANGLE to the desktop GL backend, which is
 * what Chrome on Linux uses; left to choose, it can land on the Vulkan backend.
 *
 * 2D canvas stays on the CPU. Accelerated 2D canvas antialiases through
 * whichever ANGLE backend the host has, which is visible in the pixels and
 * cannot agree with a Windows identity (Direct3D 11); the CPU rasterizer is
 * the same on every backend. WebGL, WebGPU and compositing keep the GPU.
 */
export const GPU_SWITCHES: readonly string[] = [
	"--ignore-gpu-blocklist",
	"--enable-gpu-rasterization",
	"--enable-zero-copy",
	"--use-gl=angle",
	"--use-angle=gl",
	"--disable-accelerated-2d-canvas",
];

export class GpuDisplay extends CoreGpuDisplay {
	static override virtualGpu = VIRTUAL_GPU;
}
