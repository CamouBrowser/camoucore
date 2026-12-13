/**
 * headless="virtual-gpu": a headless Xorg server pinned to one GPU. This
 * launcher's binding of core/src/launcher/gpudisplay.ts, and Firefox's GPU prefs.
 *
 * TypeScript twin of python/camoucat/src/gpudisplay.py.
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

export const {
	selectGpu,
	headlessRenderNode,
	xorgConfig,
	configName,
	setupCommand,
	setupScript,
} = VIRTUAL_GPU;

/**
 * Firefox's GPU paths, on by default for this display only; the caller's prefs
 * win. webgl.force-enabled is set by every launch already. Forcing the
 * accelerated canvas made 2D canvas match Windows Firefox on the same card.
 */
export const GPU_PREFS: Record<string, boolean> = {
	"gfx.webrender.all": true,
	"layers.acceleration.force-enabled": true,
	"gfx.x11-egl.enabled": true,
	"gfx.canvas.accelerated": true,
	"gfx.canvas.accelerated.force-enabled": true,
};

export class GpuDisplay extends CoreGpuDisplay {
	static override virtualGpu = VIRTUAL_GPU;
}
