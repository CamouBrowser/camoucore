/**
 * GPUs the installed BrowserForge model records for the Firefox the tests
 * launch (Python: tests/recorded_gpus.py).
 *
 * Tests that need an Intel Mac take one from the data rather than naming
 * fpgen's strings: a model trained on human recordings only holds a GPU that
 * enough of them reported (k-anonymity), and before ANGLE_METAL_FROM no Intel
 * Mac has yet.
 */

import { comparePyStr } from "../../core/src/pycompat.js";
import { gpuFitsOs, withFirefoxRelease } from "../src/coherence.js";
import { firefoxGpus as recordedGpus } from "../src/webgl.js";

type Gpu = [string, string];

/** What the launch tests report as the installed build. */
export const TEST_FIREFOX = "150";

export function firefoxGpus(
	targetOs: string,
	version: string = TEST_FIREFOX,
): Gpu[] {
	return withFirefoxRelease(version, () => recordedGpus(targetOs));
}

export function intelMacGpus(version: string = TEST_FIREFOX): Gpu[] {
	return firefoxGpus("mac", version)
		.filter(
			([, renderer]) =>
				gpuFitsOs(renderer, "mac") && !renderer.includes("Apple M"),
		)
		.sort((a, b) => comparePyStr(a[0], b[0]) || comparePyStr(a[1], b[1]));
}

/** A recorded Intel Mac GPU, or null when the model has none: skip then. */
export function intelMacGpu(version: string = TEST_FIREFOX): Gpu | null {
	const gpus = intelMacGpus(version);
	if (!gpus.length) return null;
	return gpus.find(([, renderer]) => renderer.includes("Intel")) ?? gpus[0];
}
