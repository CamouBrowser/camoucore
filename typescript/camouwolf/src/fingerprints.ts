/**
 * Chrome identities: drawing one with fpgen and turning it into Camouwolf config.
 *
 * An fpgen fingerprint is one recorded Chrome on one real machine, so its
 * fields agree with each other; the launcher maps them and leaves them
 * together. What the record cannot know is filled in afterwards: the Chromium
 * milestone the binary really is, and the client hints that milestone and OS
 * imply (clienthints.ts).
 *
 * TypeScript twin of python/camouwolf/src/fingerprints.py.
 */

import * as random from "python-random";
import {
	generate,
	InvalidConstraints,
	RestrictiveConstraints,
	type TraceResult,
	trace,
} from "../../core/src/browserforge-model.js";
import { supported as cpuAffinitySupported } from "../../core/src/cpu_affinity.js";
import {
	FPGEN_OS,
	handleScreenXY,
	handleWindowSize,
	hostCpuCount,
	SOFTWARE_RENDERERS,
} from "../../core/src/launcher/fingerprints.js";
import { type OsKey, retargetUserAgent, uaOs } from "./clienthints.js";
import { ValueError } from "./exceptions.js";
import { LAUNCHER_CONSTANTS, loadDataFile } from "./paths.js";
import { isPlainObject, num, pyStr, pyStrRepr, pyTruthy } from "./pycompat.js";
import { webglIdentity } from "./webgl.js";

export {
	clampScreenToDisplay,
	clampWindowDimensions,
	FPGEN_OS,
	handleScreenXY,
	handleWindowSize,
	hostCpuCount,
	MODERN_SCREEN_FLOOR,
	raiseScreenToModernFloor,
} from "../../core/src/launcher/fingerprints.js";

type Config = Record<string, any>;

/** The fpgen mapping file. */
export const FPGEN_DATA: Readonly<Record<string, any>> =
	loadDataFile<Record<string, any>>("fpgen.yml");

/** Camouwolf's OS names and the keys the rest of the launcher uses for them. */
export const OS_KEYS: Readonly<Record<string, OsKey>> = {
	macos: "mac",
	windows: "win",
	linux: "lin",
};
export const OS_NAMES: Readonly<Record<OsKey, string>> = {
	mac: "macos",
	win: "windows",
	lin: "linux",
};

/** The OS name ('macos', 'windows', 'linux') a navigator.platform belongs to. */
export function platformToOs(platform: string): string {
	if (platform.startsWith("Mac")) return "macos";
	if (platform.startsWith("Win")) return "windows";
	return "linux";
}

function isNone(value: unknown): boolean {
	return value === null || value === undefined;
}

/** isinstance(value, int): a bool counts, an integral float does not reach here. */
function isInt(value: unknown): value is number | boolean {
	return (
		typeof value === "boolean" ||
		(typeof value === "number" && Number.isInteger(value))
	);
}

export interface ScreenBounds {
	minWidth?: number | null;
	maxWidth?: number | null;
	minHeight?: number | null;
	maxHeight?: number | null;
}

/**
 * A bound on the screen a generated fingerprint may claim: the generated
 * screen must fit inside the given fields.
 */
export class Screen {
	minWidth: number | null;
	maxWidth: number | null;
	minHeight: number | null;
	maxHeight: number | null;

	constructor({
		minWidth = null,
		maxWidth = null,
		minHeight = null,
		maxHeight = null,
	}: ScreenBounds = {}) {
		this.minWidth = minWidth;
		this.maxWidth = maxWidth;
		this.minHeight = minHeight;
		this.maxHeight = maxHeight;
	}

	/**
	 * The bound, as fpgen conditions. fpgen takes a predicate per field and
	 * rejects a value the predicate refuses, so a range is a closure rather
	 * than a list of allowed values.
	 */
	asConditions(): Record<string, (value: unknown) => boolean> {
		const conditions: Record<string, (value: unknown) => boolean> = {};
		const {
			minWidth: loW,
			maxWidth: hiW,
			minHeight: loH,
			maxHeight: hiH,
		} = this;
		const within = (v: unknown, lo: number | null, hi: number | null) =>
			isInt(v) &&
			(lo === null || Number(v) >= lo) &&
			(hi === null || Number(v) <= hi);
		if (loW !== null || hiW !== null)
			conditions["screen.width"] = (w) => within(w, loW, hiW);
		if (loH !== null || hiH !== null)
			conditions["screen.height"] = (h) => within(h, loH, hiH);
		return conditions;
	}

	/** dataclasses.asdict(), with the Python field names. */
	toPyDict(): Record<string, number | null> {
		return {
			min_width: this.minWidth,
			max_width: this.maxWidth,
			min_height: this.minHeight,
			max_height: this.maxHeight,
		};
	}
}

/**
 * Core counts real desktop machines ship with, from the recorded presets. 2 is
 * excluded although the scraped corpus has it: no Apple Silicon part has fewer
 * than 8 cores, so 2 beside the common "Apple M1" renderer is a machine that
 * does not exist. A host outside the table is snapped into it.
 */
export const PLAUSIBLE_CORE_COUNTS: readonly number[] =
	LAUNCHER_CONSTANTS.plausibleCoreCounts;

export interface HostCpu {
	/** Logical CPUs of the host (default: hostCpuCount()). */
	cpuCount?: number | null;
	/** Whether the host can pin processes to cores (default: cpu_affinity.supported()). */
	canPinHost?: boolean;
}

/**
 * The navigator.hardwareConcurrency a launch reports for a drawn count: the
 * host's parallelism, snapped DOWN into PLAUSIBLE_CORE_COUNTS -- or the drawn
 * value (snapped, capped by the host) when the browser can be pinned to that
 * many cores. null when the host's count is unknown (the drawn value then
 * stands).
 *
 * @param canPin false when nothing will pin the browser (launchServer, or
 *   launchOptions used directly); undefined/null: whatever the host supports.
 * @param host overrides for the host probes (tests).
 */
export function reportedCores(
	drawn: unknown,
	canPin?: boolean | null,
	host: HostCpu = {},
): number | null {
	const n = "cpuCount" in host ? host.cpuCount : hostCpuCount();
	if (!n) return null;
	const pinnable =
		(host.canPinHost ?? cpuAffinitySupported()) && canPin !== false;

	const cap = Math.trunc(n);
	if (typeof drawn === "boolean") drawn = Number(drawn); // a Python bool is an int
	if (
		pinnable &&
		typeof drawn === "number" &&
		Number.isInteger(drawn) &&
		drawn >= 1
	) {
		// The draw is kept for diversity, snapped down into the table and capped
		// by the host so pinning can honour it.
		const target = Math.min(drawn, cap);
		const allowed = PLAUSIBLE_CORE_COUNTS.filter((c) => c <= target);
		return allowed.length
			? allowed[allowed.length - 1]
			: PLAUSIBLE_CORE_COUNTS[0];
	}
	const hostAllowed = PLAUSIBLE_CORE_COUNTS.filter((c) => c <= cap);
	return hostAllowed.length
		? hostAllowed[hostAllowed.length - 1]
		: PLAUSIBLE_CORE_COUNTS[0];
}

/**
 * Set navigator.hardwareConcurrency to what the launch reports
 * (reportedCores). A caller that sets it themselves is left alone by the
 * launcher, which does not call this then.
 */
export function fixHardwareConcurrency(
	config: Config,
	canPin?: boolean | null,
	host: HostCpu = {},
): void {
	const cores = reportedCores(
		config["navigator.hardwareConcurrency"],
		canPin,
		host,
	);
	if (cores !== null) config["navigator.hardwareConcurrency"] = cores;
}

/**
 * navigator.deviceMemory drawn from fpgen's records of Chrome on this OS with
 * this many cores, among the values `allowed` accepts.
 *
 * The launch replaces the drawn core count with the host's, so the record's
 * memory belongs to another machine. With no record at that core count the
 * OS's own spread is used; null when nothing recorded is allowed.
 */
export function drawDeviceMemory(
	targetOs: string,
	cores: number,
	allowed: (value: unknown) => boolean,
): number | null {
	for (const conditions of [{ "navigator.hardwareConcurrency": cores }, {}]) {
		let traced: TraceResult[];
		try {
			traced = trace("navigator.deviceMemory", {
				browser: "Chrome",
				os: FPGEN_OS[targetOs],
				...conditions,
			}) as TraceResult[];
		} catch (err) {
			if (err instanceof RestrictiveConstraints) continue;
			throw err;
		}
		const choices = traced
			.filter((t) => allowed(t.value))
			.map((t): [number, number] => [t.value as number, t.probability])
			.sort((a, b) => b[1] - a[1] || a[0] - b[0]);
		if (choices.length) {
			let point =
				random.random() * choices.reduce((total, [, p]) => total + p, 0);
			for (const [value, probability] of choices) {
				point -= probability;
				if (point < 0) return value;
			}
			return choices[choices.length - 1][0];
		}
	}
	return null;
}

/** Keep the window box inside the screen: 0 <= screenX/Y <= screen - outer. */
export function clampWindowPosition(config: Config): void {
	for (const [axis, posKey] of [
		["Width", "window.screenX"],
		["Height", "window.screenY"],
	] as const) {
		const screen = config[`screen.${axis.toLowerCase()}`];
		const outer = config[`window.outer${axis}`];
		const pos = config[posKey];
		if (isNone(pos) || !(pyTruthy(screen) && pyTruthy(outer))) continue;
		config[posKey] = Math.max(0, Math.min(num(pos), num(screen) - num(outer)));
	}
}

/** `rounding` of a device-pixel edge, unless it is within 0.001 of a whole pixel. */
function outward(value: number, rounding: (v: number) => number): number {
	const nearest = Math.round(value);
	return Math.abs(nearest - value) < Math.fround(0.001)
		? nearest
		: rounding(value);
}

/**
 * The window position and size, in CSS pixels, Chrome reads back on X11 for a
 * window it was asked to open at `position` and `size`.
 *
 * The bounds go to device pixels as ToPixelRect (float32, enclosing rect, a
 * 0.001 rounding allowance) and come back as ToDIPRect (float32 times
 * 1.f/scale, enclosing rect, no allowance), so at 1.75 a 1000 px window is
 * reported 1001 px wide.
 */
export function chromeWindowReports(
	position: number,
	size: number,
	dpr: number,
): [number, number] {
	const f = Math.fround;
	const scale = f(dpr);
	const left = f(f(position) * scale);
	const right = f(left + f(f(size) * scale));
	const leftPx = outward(left, Math.floor);
	const rightPx = outward(right, Math.ceil);
	const inverse = f(1 / scale);
	const back = f(f(leftPx) * inverse);
	const backRight = f(back + f(f(rightPx - leftPx) * inverse));
	return [Math.floor(back), Math.ceil(backRight) - Math.floor(back)];
}

/**
 * The innerWidth Chrome reports in a window `width` CSS pixels wide.
 *
 * The page spans the window, sized up to whole device pixels and read back
 * to the nearest CSS pixel, so at 1.25 a window 1537 wide reports an
 * innerWidth of 1538, wider than the window itself.
 */
export function chromeViewportWidth(width: number, dpr: number): number {
	const f = Math.fround;
	const scale = f(dpr);
	return Math.floor(outward(f(f(width) * scale), Math.ceil) / scale + 0.5);
}

/** (switch input, what Chrome reports for it) around `position`, `size`. */
function windowInputs(
	position: number,
	size: number,
	dpr: number,
): [[number, number], [number, number]][] {
	const out: [[number, number], [number, number]][] = [];
	for (let p = Math.max(0, position - 8); p < position + 3; p++) {
		for (let z = Math.max(1, size - 16); z < size + 5; z++) {
			out.push([[p, z], chromeWindowReports(p, z, dpr)]);
		}
	}
	return out;
}

/**
 * Claim the nearest window Chrome can report at its devicePixelRatio.
 *
 * At a fractional ratio some positions and sizes are never read back (at 1.75
 * no window reports screenX 7). The claim moves to the nearest one Chrome
 * does report, inside the drawn window's box so it still fits the screen, and
 * no narrower than the page Chrome lays out in it.
 */
export function snapWindowToDevicePixels(config: Config): void {
	const dpr = num(config["window.devicePixelRatio"] || 1);
	for (const [axis, posKey] of [
		["Width", "window.screenX"],
		["Height", "window.screenY"],
	] as const) {
		const sizeKey = `window.outer${axis}`;
		const size = config[sizeKey];
		if (!pyTruthy(size)) continue;
		const position = num(config[posKey] || 0);
		let best: [number, number] | undefined;
		let bestShift = Number.POSITIVE_INFINITY;
		for (const [, seen] of windowInputs(position, num(size), dpr)) {
			if (!(position >= seen[0] && seen[0] >= 0)) continue;
			if (seen[0] + seen[1] > position + num(size)) continue;
			// Down the window the toolbar keeps the page shorter than it; across, the page spans it.
			if (axis === "Width" && chromeViewportWidth(seen[1], dpr) > seen[1])
				continue;
			const shift =
				Math.abs(position - seen[0]) + Math.abs(num(size) - seen[1]);
			if (shift < bestShift) {
				best = seen;
				bestShift = shift;
			}
		}
		if (best) {
			config[sizeKey] = best[1];
			if (posKey in config) config[posKey] = best[0];
		}
	}
}

/**
 * The --window-position/--window-size values Chrome reports back as
 * `position`, `size`; the claim itself when no input near it does.
 */
export function windowSwitchBounds(
	position: number,
	size: number,
	dpr: number,
): [number, number] {
	for (const [given, seen] of windowInputs(position, size, dpr)) {
		if (seen[0] === position && seen[1] === size) return given;
	}
	return [position, size];
}

/**
 * The notched MacBook panels' scaled resolutions and the 24" iMac's default,
 * which only Apple Silicon Macs have, as "WxH".
 */
export const APPLE_SILICON_PANELS: ReadonlySet<string> = new Set(
	Object.values(LAUNCHER_CONSTANTS.appleSiliconPanels).flatMap((panels) =>
		panels.map(([width, height]) => `${width}x${height}`),
	),
);

/**
 * The screens a Mac reports, as "WxH": the sizes fpgen records for Chrome on
 * macOS, less the Windows-laptop panels a Mac never has built in (1366x768
 * and everything under the floor), plus the scaled modes of Apple's own panels.
 */
export const MAC_SCREEN_SIZES: ReadonlySet<string> = new Set([
	...LAUNCHER_CONSTANTS.macScreenSizes.map(([w, h]) => `${w}x${h}`),
	...APPLE_SILICON_PANELS,
]);

/**
 * Put a Mac identity on the Mac screen nearest its own that fits the display.
 *
 * The floor, a zoomed ratio's rescale and the display clamp each move a
 * screen to a size of their own making, and on a Mac that is a size no Mac
 * reports. Keeps the menu-bar and Dock gaps (screen - avail). The notched
 * panels' modes are only offered to an Apple Silicon GPU, the one Mac they
 * come in. With no Mac screen inside the display the screen is left to
 * clampScreenToDisplay, and the coherence check reports it.
 */
export function fitMacScreen(
	config: Config,
	maxWidth: number | null | undefined,
	maxHeight: number | null | undefined,
	renderer?: string | null,
): void {
	const width = config["screen.width"];
	const height = config["screen.height"];
	if (!(pyTruthy(width) && pyTruthy(height))) return;
	const appleSilicon = pyStr(renderer ?? "").includes("Apple M");
	const fits = [...MAC_SCREEN_SIZES]
		.filter((size) => appleSilicon || !APPLE_SILICON_PANELS.has(size))
		.map((size) => size.split("x").map(Number) as [number, number])
		.filter(
			([w, h]) =>
				(!maxWidth || w <= maxWidth) && (!maxHeight || h <= maxHeight),
		);
	const [w0, h0] = [num(width), num(height)];
	if (!fits.length || fits.some(([w, h]) => w === w0 && h === h0)) return;
	const distance = ([w, h]: [number, number]) =>
		Math.abs(w - w0) + Math.abs(h - h0);
	const [newW, newH] = fits.reduce((best, size) =>
		distance(size) < distance(best) ||
		(distance(size) === distance(best) && size[0] * size[1] > best[0] * best[1])
			? size
			: best,
	);
	for (const [axis, old, next] of [
		["Width", w0, newW],
		["Height", h0, newH],
	] as const) {
		const avail = config[`screen.avail${axis}`];
		config[`screen.${axis.toLowerCase()}`] = next;
		if (pyTruthy(avail)) {
			config[`screen.avail${axis}`] = Math.max(
				1,
				next - Math.max(0, old - num(avail)),
			);
		}
	}
}

/**
 * Whether `renderer` is a software rasterizer rather than real hardware.
 * Case-insensitive: fpgen hands a condition's predicate the value lowercased.
 */
export function isSoftwareRenderer(
	renderer: string | null | undefined,
): boolean {
	if (!renderer) return false;
	const lowered = renderer.toLowerCase();
	return SOFTWARE_RENDERERS.some((name) =>
		lowered.includes(name.toLowerCase()),
	);
}

/**
 * The taskbar, menu bar or panel a desktop reserves, in CSS pixels. A screen
 * whose available area equals its whole area on both axes has none, which only
 * a kiosk shows.
 */
export const TASKBAR_HEIGHT: Readonly<Record<OsKey, number>> =
	LAUNCHER_CONSTANTS.taskbarHeight;

/** Reserve the OS's taskbar when the identity's available area is its whole screen. */
export function fixScreenNoTaskbar(config: Config, targetOs: OsKey): void {
	const width = config["screen.width"];
	const height = config["screen.height"];
	if (!(pyTruthy(width) && pyTruthy(height))) return;
	const availW = config["screen.availWidth"];
	const availH = config["screen.availHeight"];
	if (isNone(availW) || isNone(availH)) return;
	if (num(availW) !== num(width) || num(availH) !== num(height)) return;
	const taskbar = TASKBAR_HEIGHT[targetOs];
	config["screen.availHeight"] = num(height) - taskbar;
	if (targetOs === "mac") config["screen.availTop"] = taskbar;
	const outer = config["window.outerHeight"];
	if (pyTruthy(outer) && num(outer) > num(height) - taskbar) {
		config["window.outerHeight"] = num(height) - taskbar;
	}
}

/**
 * Families every installation of the OS has. fpgen records the fonts a probe
 * list found, so a short record (six families on some Linux machines) would
 * otherwise leave a page with almost nothing to render in.
 */
export const ESSENTIAL_FONTS: Readonly<Record<OsKey, string[]>> =
	LAUNCHER_CONSTANTS.essentialFonts;

/**
 * The families each OS's persona can render from the shipped font bundle
 * (scripts/gen-bundle-fonts.py). A claimed family the bundle cannot render is
 * caught by one measureText call, so nothing outside this list is claimed.
 */
const BUNDLE_FONTS: Readonly<Record<OsKey, ReadonlySet<string>>> = (() => {
	const { families } = loadDataFile<{ families: Record<OsKey, string[]> }>(
		"data/bundle-fonts.json",
	);
	const lower = (os: OsKey) =>
		new Set(families[os].map((f) => f.toLowerCase()));
	return { win: lower("win"), mac: lower("mac"), lin: lower("lin") };
})();

/**
 * The devices a machine with nothing plugged in enumerates, before the page
 * has media permission: one entry per kind, with empty id, label and group.
 */
export const MEDIA_DEVICE_KINDS: readonly string[] = [
	"audioinput",
	"videoinput",
	"audiooutput",
];
export const DEFAULT_MEDIA_DEVICES: Readonly<Record<OsKey, string[]>> = {
	win: ["audioinput|||", "videoinput|||", "audiooutput|||"],
	mac: ["audioinput|||", "videoinput|||", "audiooutput|||"],
	lin: ["audioinput|||", "audiooutput|||"],
};

/**
 * fpgen's device counts as `mediaDevices:enumerated` entries.
 *
 * Before a page holds media permission Chrome lists at most one device of
 * each kind, with empty deviceId, label and groupId.
 */
export function mediaDevices(devices: unknown): string[] | null {
	if (!isPlainObject(devices)) return null;
	const listed = MEDIA_DEVICE_KINDS.filter(
		(kind) => num(pyTruthy(devices[kind]) ? devices[kind] : 0) > 0,
	).map((kind) => `${kind}|||`);
	return listed.length ? listed : null;
}

/**
 * fpgen's speechSynthesis voices as `voices` entries: name|lang|uri|local|default.
 *
 * Network voices (Google's) only with `network`: they come with Chrome, not
 * Chromium, so only a build whose product is Chrome claims them.
 */
export function packVoices(voices: unknown, network = false): string[] | null {
	if (!Array.isArray(voices)) return null;
	const packed: string[] = [];
	for (const voice of voices) {
		if (
			!isPlainObject(voice) ||
			!pyTruthy(voice.name) ||
			!pyTruthy(voice.lang) ||
			(!network && !pyTruthy(voice.localService))
		) {
			continue;
		}
		const fields = [
			voice.name,
			voice.lang,
			pyTruthy(voice.voiceURI) ? voice.voiceURI : voice.name,
		].map(pyStr);
		// The separator; no recorded voice has one.
		if (fields.some((field) => field.includes("|"))) continue;
		packed.push(
			[
				...fields,
				pyTruthy(voice.localService) ? "1" : "0",
				pyTruthy(voice.default) ? "1" : "0",
			].join("|"),
		);
	}
	return packed.length ? packed : null;
}

/** A WebCodecs codec string's prefix, as media::GetCodecName names the codec. */
export const CODEC_NAMES: Record<string, string> = {
	avc1: "h264",
	avc3: "h264",
	vp8: "vp8",
	vp09: "vp9",
	av01: "av1",
	hev1: "hevc",
	hvc1: "hevc",
};

/**
 * The receive formats Chrome's hardware decoder factory adds for a codec: H264
 * High at the fixed level 3.1, and HEVC Main and Main 10 at the level of an
 * 8K-capable decoder (what a recorded macOS Chrome reports).
 */
export const RTC_DECODE_FORMATS: Record<string, string[]> = {
	h264: [
		"H264|level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=64001f",
		"H264|level-asymmetry-allowed=1;packetization-mode=0;profile-level-id=64001f",
	],
	hevc: [
		"H265|level-id=180;profile-id=1;tier-flag=0;tx-mode=SRST",
		"H265|level-id=180;profile-id=2;tier-flag=0;tx-mode=SRST",
	],
};

/**
 * The identity's PublicKeyCredential.getClientCapabilities() answers, as webauthn:capabilities.
 *
 * The browser answers Web Bluetooth as a machine with no adapter, and hybrid
 * transport needs one, so it is claimed off and the passkey platform
 * authenticator, which Chrome computes as either, follows Windows Hello alone.
 */
export function webauthnCapabilities(
	fingerprint: Record<string, any>,
): Record<string, any> {
	const recorded = fingerprint.webauthnCapabilities;
	if (!recorded || typeof recorded !== "object" || Array.isArray(recorded))
		return {};
	const capabilities: Record<string, boolean> = {};
	for (const [name, value] of Object.entries(recorded))
		if (typeof value === "boolean") capabilities[name] = value;
	if (!Object.keys(capabilities).length) return {};
	capabilities.hybridTransport = false;
	if ("passkeyPlatformAuthenticator" in capabilities)
		capabilities.passkeyPlatformAuthenticator =
			capabilities.userVerifyingPlatformAuthenticator === true;
	return { "webauthn:capabilities": capabilities };
}

/**
 * The identity's hardware codecs, as the media:* keys.
 *
 * A decoder is the GPU's when the record decoded it with prefer-hardware. The
 * hardware encoders are the sender formats software never offers (H264 High,
 * H265). AAC is encoded by the OS on Windows and macOS. A record without the
 * data claims nothing.
 */
export function platformCodecs(
	fingerprint: Record<string, any>,
	targetOs: OsKey | null,
): Record<string, string[]> {
	const support = fingerprint.mediaDecoderSupport ?? {};
	let decoders = support.video;
	if (decoders === undefined && isPlainObject(support.videoDecode)) {
		// BrowserForge records one flag per "codec:preference" (isConfigSupported with that
		// hardwareAcceleration); fpgen listed the configs each codec decoded.
		const listed: Record<string, Array<{ hardwareAcceleration: string }>> = {};
		for (const [key, supported] of Object.entries(support.videoDecode)) {
			const at = key.lastIndexOf(":");
			if (supported !== true || at <= 0) continue;
			const codec = key.slice(0, at);
			listed[codec] ??= [];
			listed[codec].push({ hardwareAcceleration: key.slice(at + 1) });
		}
		decoders = listed;
	}
	const codecs = fingerprint.rtcCapabilities?.video?.codecs;
	if (!isPlainObject(decoders) || !Array.isArray(codecs)) return {};
	const decoded = new Set<string>();
	for (const [codec, configs] of Object.entries(decoders)) {
		const name = CODEC_NAMES[codec.split(".", 1)[0]];
		if (
			name &&
			Array.isArray(configs) &&
			configs.some(
				(config) =>
					isPlainObject(config) &&
					Object.keys(config).length === 1 &&
					config.hardwareAcceleration === "prefer-hardware",
			)
		) {
			decoded.add(name);
		}
	}
	const encodeFormats: string[] = [];
	const encoded = new Set<string>();
	for (const codec of codecs) {
		const name = pyStr(codec?.mimeType ?? "").replace(/^video\//, "");
		const fmtp = codec?.sdpFmtpLine ?? "";
		if (
			name === "H265" ||
			(name === "H264" && fmtp.includes("profile-level-id=64"))
		) {
			encodeFormats.push(`${name}|${fmtp}`);
			encoded.add(name === "H265" ? "hevc" : "h264");
		}
	}
	if (targetOs === "win" || targetOs === "mac") encoded.add("aac");
	const decodedList = [...decoded].sort();
	return {
		"media:platformDecoders": decodedList,
		"media:platformEncoders": [...encoded].sort(),
		"media:rtcEncodeFormats": encodeFormats,
		"media:rtcDecodeFormats": decodedList.flatMap(
			(codec) => RTC_DECODE_FORMATS[codec] ?? [],
		),
	};
}

/**
 * The WebGPU adapter of an fpgen record, as webGpu:* keys.
 *
 * The preferred canvas format is the OS's, so it is claimed from any record,
 * including one of a machine that had no adapter (an empty list), except on a
 * Linux identity: the browser is Chrome on Linux at its own milestone, and
 * fpgen's Linux records predate the milestone that moved Linux to rgba8unorm.
 * The adapter is claimed only from a record of the identity's GPU, which
 * gpuInfo names in unmaskedRenderer.
 */
export function webgpuAdapter(
	gpuInfo: unknown,
	renderer: unknown,
	targetOs: string | null | undefined,
): Record<string, unknown> {
	if (!isPlainObject(gpuInfo)) return {};
	const out: Record<string, unknown> = {};
	const format = gpuInfo.preferredCanvasFormat;
	if (
		targetOs !== "lin" &&
		(format === "bgra8unorm" || format === "rgba8unorm")
	) {
		out["webGpu:preferredCanvasFormat"] = format;
	}
	if (!renderer || gpuInfo.unmaskedRenderer !== renderer) return out;
	const adapter = gpuInfo.adapter;
	const dflt = isPlainObject(adapter) ? adapter.default : null;
	const info = isPlainObject(dflt) ? dflt.info : null;
	if (!isPlainObject(info)) return out;
	for (const key of ["vendor", "architecture", "device"]) {
		if (typeof info[key] === "string") out[`webGpu:${key}`] = info[key];
	}
	for (const key of ["subgroupMinSize", "subgroupMaxSize"]) {
		if (Number.isInteger(info[key]) && info[key] >= 0) {
			out[`webGpu:${key}`] = info[key];
		}
	}
	const features = dflt.features;
	if (Array.isArray(features) && features.every((f) => typeof f === "string")) {
		out["webGpu:features"] = features;
	}
	const limits = dflt.limits;
	if (isPlainObject(limits)) {
		const numeric = Object.fromEntries(
			Object.entries(limits).filter(
				([, v]) => Number.isInteger(v) || typeof v === "bigint",
			),
		);
		if (Object.keys(numeric).length) out["webGpu:limits"] = numeric;
	}
	return out;
}

/**
 * The identity's installed families: the record's, with the OS's own, less
 * any the bundle cannot render for that OS.
 */
export function fontList(fonts: unknown, targetOs: OsKey): string[] | null {
	if (!Array.isArray(fonts) || !fonts.length) return null;
	const shippable = BUNDLE_FONTS[targetOs];
	const families = new Map<string, string>();
	for (const name of [...fonts, ...ESSENTIAL_FONTS[targetOs]]) {
		if (typeof name !== "string") continue;
		const key = name.toLowerCase();
		if (shippable.has(key) && !families.has(key)) families.set(key, name);
	}
	return [...families.values()];
}

/** Copy the scalar fields fpgen.yml names into Camouwolf config properties. */
function castToProperties(
	camouwolfData: Config,
	castEnum: Record<string, any>,
	fp: Record<string, any>,
): void {
	for (const [key, raw] of Object.entries(fp)) {
		const typeKey = Object.hasOwn(castEnum, key) ? castEnum[key] : undefined;
		if (!pyTruthy(typeKey)) continue;
		if (isPlainObject(raw)) {
			if (isPlainObject(typeKey)) castToProperties(camouwolfData, typeKey, raw);
			continue;
		}
		// fpgen writes a field the browser did not have as None or "undefined".
		if (isNone(raw) || raw === "" || raw === "undefined" || Array.isArray(raw))
			continue;
		if (typeof typeKey !== "string") continue;
		let data: any = raw;
		// Fix values that are out of bounds
		if (typeKey.startsWith("screen.") && isInt(data) && Number(data) < 0)
			data = 0;
		camouwolfData[typeKey] = data;
	}
}

/** The OS key ('win', 'mac', 'lin') an fpgen fingerprint was recorded on. */
export function fingerprintOs(fingerprint: Record<string, any>): OsKey | null {
	const navigator = pyTruthy(fingerprint.navigator)
		? fingerprint.navigator
		: {};
	const userAgent = navigator.userAgent;
	return typeof userAgent === "string" ? uaOs(userAgent) : null;
}

/**
 * Converts an fpgen Chrome fingerprint to a Camouwolf config.
 *
 * `chromeVersion` is the Chromium milestone of the browser that will run; the
 * recorded user agent is rewritten to it. `networkVoices` keeps the recorded
 * network voices, for a build whose product is Chrome (packVoices).
 */
export function fromFpgen(
	fingerprint: Record<string, any>,
	chromeVersion?: string | number | null,
	networkVoices = false,
): Config {
	const camouwolfData: Config = {};
	castToProperties(camouwolfData, FPGEN_DATA, fingerprint);
	handleScreenXY(camouwolfData, fingerprint);

	const userAgent = camouwolfData["navigator.userAgent"];
	if (pyTruthy(chromeVersion) && typeof userAgent === "string") {
		camouwolfData["navigator.userAgent"] = retargetUserAgent(
			userAgent,
			pyStr(chromeVersion).split(".", 1)[0],
		);
	}
	const targetOs = fingerprintOs(fingerprint);

	const voices = packVoices(fingerprint.voices, networkVoices);
	if (voices) camouwolfData.voices = voices;
	Object.assign(
		camouwolfData,
		webglIdentity(fingerprint, camouwolfData["webGl:renderer"]),
		webgpuAdapter(
			fingerprint.gpuInfo,
			camouwolfData["webGl:renderer"],
			targetOs,
		),
		platformCodecs(fingerprint, targetOs),
		webauthnCapabilities(fingerprint),
	);
	const devices = mediaDevices(fingerprint.devices);
	if (devices) camouwolfData["mediaDevices:enumerated"] = devices;
	if (targetOs) {
		const fonts = fontList(fingerprint.allFonts, targetOs);
		if (fonts) camouwolfData.fonts = fonts;
	}
	return camouwolfData;
}

export interface GenerateFingerprintOptions {
	/** Outer window size [width, height], applied after generation. */
	window?: readonly [number, number] | null;
	/** A bound on the generated screen (best-effort, see below). */
	screen?: Screen | null;
	/** Camouwolf OS name(s): 'linux', 'macos', 'windows' (or lin/mac/win). */
	os?: string | readonly string[] | null;
	/** Any other fpgen conditions. */
	[condition: string]: any;
}

/**
 * Generates a Chrome fingerprint with fpgen (the model must be installed:
 * `await ensureFpgenModel()`).
 *
 * `screen` bounds the generated screen; `window` overrides the outer window
 * size afterwards. `os` is Camouwolf's name for the platform ('linux',
 * 'macos', 'windows', or several); anything else is passed to fpgen as a
 * condition.
 */
export function generateFingerprint({
	window,
	screen,
	os,
	...conditions
}: GenerateFingerprintOptions = {}): Record<string, any> {
	if (os?.length) {
		const names = typeof os === "string" ? [os] : [...os];
		const resolved = names.map((n) => {
			const key = pyStr(n).toLowerCase();
			if (!Object.hasOwn(FPGEN_OS, key)) {
				throw new ValueError(
					`Unknown OS for fingerprint generation: ${pyStrRepr(key)}`,
				);
			}
			return FPGEN_OS[key];
		});
		// fpgen takes one value, or a set of alternatives (Python: a tuple; an
		// array is read as one value).
		conditions.os = resolved.length === 1 ? resolved[0] : new Set(resolved);
	}
	const screenConditions = screen ? screen.asConditions() : {};
	let fingerprint: Record<string, any>;
	try {
		fingerprint = generate({
			browser: "Chrome",
			...conditions,
			...screenConditions,
		});
	} catch (err) {
		if (
			!Object.keys(screenConditions).length ||
			// InvalidConstraints when the bound fits no screen it records,
			// RestrictiveConstraints when none fits beside the other conditions.
			!(
				err instanceof InvalidConstraints ||
				err instanceof RestrictiveConstraints
			)
		)
			throw err;
		// The screen bound is best-effort: a display the model has nothing to
		// fit (a 1x1 Xvfb, a small panel) must not stop generation, and
		// clampScreenToDisplay() still bounds the result afterwards.
		fingerprint = generate({ browser: "Chrome", ...conditions });
	}
	if (window) handleWindowSize(fingerprint, window[0], window[1]);
	return fingerprint;
}
