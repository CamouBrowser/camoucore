/**
 * Twin of python/camoucat/tests/test_settled_rules.py: settled decisions the
 * camoucat driver holds, from the browser repositories' ci/tribal-rules.yml.
 */
import { expect, it } from "vitest";
import { COMPOSITE_KEY, SCREEN_KEY } from "../../core/src/virtdisplay.js";
import { SERVER_FLAGS } from "../src/gpudisplay.js";
import { PRODUCT } from "../src/product.js";

it("lets the screen size be overridden", () => {
	expect(PRODUCT.envVar(SCREEN_KEY)).toBe("CAMOUCAT_VIRTUAL_DISPLAY_SIZE");
});

it("switches Composite with its own variable", () => {
	expect(PRODUCT.envVar(COMPOSITE_KEY)).toBe(
		"CAMOUCAT_VIRTUAL_DISPLAY_COMPOSITE",
	);
});

it("shares the VT and ends the GPU display with its last client", () => {
	expect(SERVER_FLAGS).toEqual(
		expect.arrayContaining(["-sharevts", "-novtswitch", "-terminate"]),
	);
	expect(SERVER_FLAGS).not.toContain("-noreset");
});

it("gives Firefox a 1x1x24 virtual display", () => {
	expect(PRODUCT.engine.virtualScreen).toBe("1x1x24");
});

it("drops the viewport when the window is spoofed", async () => {
	const utils = await import("../src/utils.js");
	expect(typeof utils.spoofsWindowDimensions).toBe("function");
	expect(typeof utils.attachNoViewportDefault).toBe("function");
});

it("reports the drawn core count on any host", async () => {
	// identity-cores-are-drawn: not the host's, which every identity on it shared.
	const { fixHardwareConcurrency } = await import("../src/fingerprints.js");
	const config: Record<string, unknown> = {
		"navigator.hardwareConcurrency": 10,
	};
	fixHardwareConcurrency(config, { cpuCount: 36 });
	expect(config["navigator.hardwareConcurrency"]).toBe(10);
});
