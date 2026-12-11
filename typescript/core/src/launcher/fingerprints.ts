/**
 * The fingerprint code every launcher shares: fpgen's OS names and the screen
 * and window geometry an fpgen record is fitted to before launch. Each
 * launcher's fingerprints module maps a record into its own config.
 *
 * TypeScript twin of python/core/src/launcher/fingerprints.py.
 */
import * as random from "python-random";
import { hostCoreCount } from "../cpu_affinity.js";
import { num, pyTruthy } from "../pycompat.js";

type Config = Record<string, any>;

/** Python dict.get(key, default): the default only when the key is absent. */
function get(config: Config, key: string, dflt: any = undefined): any {
	return Object.hasOwn(config, key) ? config[key] : dflt;
}

function isNone(value: unknown): boolean {
	return value === null || value === undefined;
}

/** fpgen's OS names, from the launchers'. */
export const FPGEN_OS: Readonly<Record<string, string>> = {
	lin: "Linux",
	linux: "Linux",
	mac: "macOS",
	macos: "macOS",
	win: "Windows",
	windows: "Windows",
};

/** Logical CPUs this process may actually run on (cgroup/affinity aware). */
export function hostCpuCount(): number | null {
	return hostCoreCount() || null;
}

/** Enforce inner <= outer <= avail <= screen on both axes. */
export function clampWindowDimensions(config: Config): void {
	for (const axis of ["Width", "Height"]) {
		const screen = config[`screen.${axis.toLowerCase()}`];
		const avail = config[`screen.avail${axis}`];
		const outer = config[`window.outer${axis}`];
		const inner = config[`window.inner${axis}`];

		// avail must not exceed screen
		if (pyTruthy(screen) && pyTruthy(avail) && num(avail) > num(screen)) {
			config[`screen.avail${axis}`] = screen;
		}
		const availClamped = get(config, `screen.avail${axis}`, screen);

		// outer must not exceed avail (or screen if avail is unknown)
		const outerCap = !isNone(availClamped) ? availClamped : screen;
		if (pyTruthy(outer) && pyTruthy(outerCap) && num(outer) > num(outerCap)) {
			const chrome = pyTruthy(inner) ? Math.max(0, num(outer) - num(inner)) : 0;
			config[`window.outer${axis}`] = outerCap;
			if (pyTruthy(inner))
				config[`window.inner${axis}`] = Math.max(1, num(outerCap) - chrome);
		}

		// inner must not exceed outer
		const outerClamped = get(config, `window.outer${axis}`, outer);
		const innerNow = config[`window.inner${axis}`];
		if (
			pyTruthy(innerNow) &&
			pyTruthy(outerClamped) &&
			num(innerNow) > num(outerClamped)
		) {
			config[`window.inner${axis}`] = outerClamped;
		}
	}
}

/**
 * Shrink screen.width/height down to the bounds of the real display, keeping
 * the taskbar delta. Run clampWindowDimensions afterwards.
 */
export function clampScreenToDisplay(
	config: Config,
	maxWidth: number | null | undefined,
	maxHeight: number | null | undefined,
): void {
	for (const [axis, cap] of [
		["width", maxWidth],
		["height", maxHeight],
	] as const) {
		const screen = config[`screen.${axis}`];
		if (!(pyTruthy(screen) && pyTruthy(cap)) || num(screen) <= (cap as number))
			continue;
		const availKey =
			axis === "width" ? "screen.availWidth" : "screen.availHeight";
		const avail = config[availKey];
		config[`screen.${axis}`] = cap;
		if (pyTruthy(avail)) {
			config[availKey] = Math.max(
				1,
				(cap as number) - Math.max(0, num(screen) - num(avail)),
			);
		}
	}
}

/** The smallest screen mainstream hardware still ships. */
export const MODERN_SCREEN_FLOOR: readonly [number, number] = [1366, 768];

/**
 * Lift netbook-era screen geometry to the modern floor, keeping the
 * screen-to-avail gaps. Call BEFORE clampScreenToDisplay.
 */
export function raiseScreenToModernFloor(config: Config): void {
	const [minW, minH] = MODERN_SCREEN_FLOOR;
	const sw = config["screen.width"];
	const sh = config["screen.height"];
	if (!(pyTruthy(sw) && pyTruthy(sh)) || (num(sw) >= minW && num(sh) >= minH))
		return;

	// Measure the gaps before mutating, or they get folded into themselves.
	const aw = config["screen.availWidth"];
	const ah = config["screen.availHeight"];
	const gapW = pyTruthy(aw) ? num(sw) - num(aw) : null;
	const gapH = pyTruthy(ah) ? num(sh) - num(ah) : null;

	const newW = Math.max(num(sw), minW);
	const newH = Math.max(num(sh), minH);
	config["screen.width"] = newW;
	config["screen.height"] = newH;
	if (gapW !== null)
		config["screen.availWidth"] = Math.max(1, newW - Math.max(0, gapW));
	if (gapH !== null)
		config["screen.availHeight"] = Math.max(1, newH - Math.max(0, gapH));
}

/**
 * Software rasterizers: a VM or headless host reports whatever resolution the
 * window manager hands it, so no screen constrains them, and a sampler must
 * never come to prefer them.
 */
export const SOFTWARE_RENDERERS: readonly string[] = [
	"llvmpipe",
	"Microsoft Basic Render Driver",
	"SwiftShader",
	"Generic Renderer",
];

/** Sets window.screenY based on the generated screenX value. */
export function handleScreenXY(
	config: Config,
	fingerprint: Record<string, any>,
): void {
	// Skip if manually provided
	if ("window.screenY" in config) return;
	const screen = pyTruthy(fingerprint.screen) ? fingerprint.screen : {};
	const window = pyTruthy(fingerprint.window) ? fingerprint.window : {};
	// Default screenX to 0 if not provided
	const screenX = window.screenX;
	if (!pyTruthy(screenX)) {
		config["window.screenX"] = 0;
		config["window.screenY"] = 0;
		return;
	}
	// If screenX is within [-50, 50], use the same value for screenY
	const x = num(screenX);
	if (Number.isInteger(x) && x >= -50 && x <= 50) {
		config["window.screenY"] = screenX;
		return;
	}
	// The generator thinks the browser is windowed. Randomly generate a screenY.
	const screenY =
		num(pyTruthy(screen.availHeight) ? screen.availHeight : 0) -
		num(pyTruthy(window.outerHeight) ? window.outerHeight : 0);
	if (screenY === 0) config["window.screenY"] = 0;
	else if (screenY > 0) config["window.screenY"] = random.randrange(0, screenY);
	else config["window.screenY"] = random.randrange(screenY, 0);
}

/** Sets a custom outer window size and centers it in the screen (in place). */
export function handleWindowSize(
	fp: Record<string, any>,
	outerWidth: number,
	outerHeight: number,
): void {
	fp.screen ??= {};
	fp.window ??= {};
	const screen = fp.screen;
	const window = fp.window;

	// Center the window on the screen
	window.screenX =
		(window.screenX || 0) +
		Math.floor(((screen.width || outerWidth) - outerWidth) / 2);
	window.screenY = Math.floor(
		((screen.height || outerHeight) - outerHeight) / 2,
	);

	// Update inner dimensions if set
	if (pyTruthy(window.innerWidth)) {
		window.innerWidth = Math.max(
			outerWidth - (window.outerWidth || 0) + window.innerWidth,
			0,
		);
	}
	if (pyTruthy(window.innerHeight)) {
		window.innerHeight = Math.max(
			outerHeight - (window.outerHeight || 0) + window.innerHeight,
			0,
		);
	}

	// Set outer dimensions
	window.outerWidth = outerWidth;
	window.outerHeight = outerHeight;
}
