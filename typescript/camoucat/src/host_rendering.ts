/**
 * What this machine renders, and covering it when the identity claims another
 * machine. The twin of host_rendering.py.
 *
 * A page can draw a canvas or a WebGL scene and read the pixels back, and those
 * pixels come from the real OS, driver and GPU whatever the identity claims. An
 * identity on the host's own OS that names no GPU claims none: the browser
 * reports its own GPU, which its pixels agree with (native). An identity on
 * another OS, or naming a GPU, cannot agree, so its canvas readback is
 * replaced with random data, as privacy.resistFingerprinting does in
 * LibreWolf, Tor Browser and Mullvad Browser. Stock Firefox does not do that.
 * WebGPU hands the page the host's adapter, so a native identity keeps it and
 * an identity claiming a GPU gets none.
 */

export type { Gpu } from "../../core/src/launcher/host_rendering.js";

export const BASELINE_OVERRIDES_PREF =
	"privacy.baselineFingerprintingProtection.overrides";

// The canvas targets privacy.resistFingerprinting turns on, and only those:
// readback without the site's permission returns random data.
export const CANVAS_PLACEHOLDER_TARGETS = [
	"+CanvasImageExtractionPrompt",
	"+CanvasExtractionBeforeUserInputIsBlocked",
	"+CanvasExtractionFromThirdPartiesIsBlocked",
] as const;

// The downloadable blocklist's pref for WebGPU and its nsIGfxInfo statuses
// (widget/GfxInfoFeatureStatusDefs.inc). A blocked device resolves
// requestAdapter() to null, as on a machine whose GPU Firefox blocks.
export const WEBGPU_BLOCKLIST_PREF = "gfx.blacklist.webgpu";
export const FEATURE_STATUS_OK = 1;
export const FEATURE_BLOCKED_DEVICE = 4;

/** Turn on the canvas placeholder, keeping any baseline overrides already set. */
export function addCanvasPlaceholder(prefs: Record<string, any>): void {
	const overrides = String(prefs[BASELINE_OVERRIDES_PREF] || "")
		.split(",")
		.filter(Boolean);
	prefs[BASELINE_OVERRIDES_PREF] = [
		...overrides,
		...CANVAS_PLACEHOLDER_TARGETS,
	].join(",");
}

export function hasCanvasPlaceholder(prefs: Record<string, any>): boolean {
	return String(prefs[BASELINE_OVERRIDES_PREF] || "").includes(
		CANVAS_PLACEHOLDER_TARGETS[0],
	);
}

/**
 * Expose navigator.gpu where Firefox on the claimed device has it, with no
 * adapter: an identity that claims `gpu` claims a GPU other than the one the
 * host's adapter describes (a native identity, which claims none, is left to
 * the browser and never comes here).
 *
 * Firefox enables WebGPU on Windows and on Apple Silicon Macs only
 * (dom.webgpu.enabled in StaticPrefList.yaml). The host's adapter would
 * contradict the claimed GPU, so requestAdapter() returns null, as Windows
 * Firefox does on the Microsoft Basic Render Driver. The status is written
 * either way, because a persistent profile saves it and the next startup
 * reads it. Prefs the caller set are kept.
 */
export function setWebgpu(
	prefs: Record<string, any>,
	targetOs: string,
	gpu: [string | undefined, string | undefined],
): void {
	// A key the caller set is kept even when its value is null, as Python's
	// setdefault keeps it.
	if (!("dom.webgpu.enabled" in prefs)) {
		prefs["dom.webgpu.enabled"] =
			targetOs === "win" || (targetOs === "mac" && gpu[0] === "Apple");
	}
	if (prefs["dom.webgpu.enabled"] && !(WEBGPU_BLOCKLIST_PREF in prefs)) {
		prefs[WEBGPU_BLOCKLIST_PREF] = FEATURE_BLOCKED_DEVICE;
	}
}
