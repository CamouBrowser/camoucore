/** BrowserForge behind the launchers' historical nested fingerprint shape. */

import {
	Generator as BrowserForgeGenerator,
	InvalidConstraints,
	InvalidNode,
	RestrictiveConstraints,
	Rng,
} from "browserforge-js";
import * as random from "python-random";
import { orjsonDumps } from "./pycompat.js";

export { InvalidConstraints, RestrictiveConstraints };

export class ValueError extends Error {}

export interface TraceResult {
	value: any;
	probability: number;
	text: string;
}

function browserName(browser: any): any {
	if (typeof browser === "string") return browser.toLowerCase();
	if (Array.isArray(browser)) return browser.map(browserName);
	if (browser instanceof Set) return new Set([...browser].map(browserName));
	return browser;
}

function osName(os: any): any {
	const names: Record<string, string> = {
		windows: "windows",
		win: "windows",
		macos: "macos",
		mac: "macos",
		linux: "linux",
		lin: "linux",
		android: "android",
		ios: "ios",
	};
	if (typeof os === "string")
		return names[os.toLowerCase()] ?? os.toLowerCase();
	if (Array.isArray(os)) return os.map(osName);
	if (os instanceof Set) return new Set([...os].map(osName));
	return os;
}

// Navigator values BrowserForge 2 keeps under their navigator. name; the rest are bare (userAgent).
const NAVIGATOR_NODES = new Set(["languages", "language", "cookieEnabled"]);

function pathName(path: string): string {
	if (path === "gpu") return "videoCard";
	if (path.startsWith("gpu.")) return `videoCard.${path.slice(4)}`;
	if (NAVIGATOR_NODES.has(path.split(".")[0])) return `navigator.${path}`;
	if (path.startsWith("navigator.")) {
		const name = path.slice(10);
		return NAVIGATOR_NODES.has(name.split(".")[0]) ? path : name;
	}
	if (path === "allFonts") return "fonts";
	return path;
}

function conditionsOf(conditions: Record<string, any>): Record<string, any> {
	return Object.fromEntries(
		Object.entries(conditions)
			.filter(([name]) => name !== "__evidence__")
			.map(([name, value]) => [pathName(name), value]),
	);
}

function screenAndWindow(
	nodes: Record<string, any>,
): [Record<string, any>, Record<string, any>] {
	const source =
		nodes.screen && typeof nodes.screen === "object" ? nodes.screen : {};
	const screenKeys = [
		"availHeight",
		"availWidth",
		"availTop",
		"availLeft",
		"colorDepth",
		"height",
		"pixelDepth",
		"width",
	];
	const windowKeys = [
		"outerHeight",
		"outerWidth",
		"innerHeight",
		"innerWidth",
		"screenX",
		"devicePixelRatio",
	];
	const screen = Object.fromEntries(
		screenKeys.filter((key) => key in source).map((key) => [key, source[key]]),
	);
	const window = Object.fromEntries(
		windowKeys.filter((key) => key in source).map((key) => [key, source[key]]),
	);
	if ("window.screenY" in nodes) window.screenY = nodes["window.screenY"];
	return [screen, window];
}

function devicesOf(nodes: Record<string, any>): any {
	if (nodes.devices != null) return nodes.devices;
	const observed = nodes.multimediaDevices;
	if (!observed || typeof observed !== "object") return undefined;
	// Counted by each device's kind (audioinput...), as `devices` is: the groups are named micros,
	// speakers and webcams.
	const counts: Record<string, number> = {};
	for (const value of Object.values(observed)) {
		if (!Array.isArray(value)) continue;
		for (const device of value) {
			const kind =
				device && typeof device === "object" ? device.kind : undefined;
			if (kind) counts[kind] = (counts[kind] ?? 0) + 1;
		}
	}
	return counts;
}

export function toFpgenShape(fingerprint: any): Record<string, any> {
	const nodes = fingerprint.nodes as Record<string, any>;
	const [screen, window] = screenAndWindow(nodes);
	const navigatorNames = [
		"userAgent",
		"userAgentData",
		"appCodeName",
		"appName",
		"appVersion",
		"doNotTrack",
		"extraProperties",
		"maxTouchPoints",
		"oscpu",
		"webdriver",
		"deviceMemory",
		"product",
		"productSub",
		"hardwareConcurrency",
		"vendor",
		"vendorSub",
		"platform",
	];
	const navigator = Object.fromEntries(
		navigatorNames
			.filter((name) => name in nodes)
			.map((name) => [name, nodes[name]]),
	);
	if (nodes["navigator.languages"] !== undefined)
		navigator.languages = nodes["navigator.languages"];
	if (nodes["navigator.language"] !== undefined)
		navigator.language = nodes["navigator.language"];
	const result: Record<string, any> = {
		navigator,
		screen,
		window,
		gpu: nodes.videoCard,
		webgl: nodes.webgl,
		webgl2: nodes.webgl2,
		gpuInfo: nodes.gpuInfo,
		allFonts: nodes.fonts ?? [],
		voices: nodes.voices,
		devices: devicesOf(nodes),
	};
	const extra = [
		"drm",
		"permissions",
		"mediaDecoderSupport",
		"mediaCapabilities",
		"mimeTypes",
		"rtcCapabilities",
		"windowFeatures",
		"cssFeatures",
		"baseFonts",
		"systemStyles",
		"document",
		"audio.context",
		"webAssemblySimd",
		"memory.jsHeapSizeLimit",
		"defaultCS",
		"webauthnCapabilities",
		"intl",
		"intl.locale",
		"network.headerOrder",
		"network.navigationHeaderOrder",
		"network.http2",
		"network.http3",
		"network.quic.ja4",
		"network.tls.ja4",
		"cpu.arch",
		"cpu.tier",
		"gpu.class",
		"gpu.model",
		"display.hz",
	];
	for (const name of extra) if (name in nodes) result[name] = nodes[name];
	return result;
}

let generator: BrowserForgeGenerator | undefined;

function runtime(): BrowserForgeGenerator {
	generator ??= new BrowserForgeGenerator();
	return generator;
}

/**
 * Both launchers are desktop browsers. BrowserForge records phones and tablets too (Firefox on
 * Android is ~7% of its Firefox), and an unconstrained draw claims one.
 */
const DEVICE = "desktop";

export class Generator {
	generate(options: Record<string, any> = {}): Record<string, any> {
		const { browser, os, screen, conditions, ...rest } = options;
		const merged = { ...(conditions ?? {}), ...rest };
		if (screen !== undefined && typeof screen !== "object")
			merged.screen = screen;
		// fpgen drew from Python's random module, so random.seed() made a launch reproducible: each
		// draw is seeded from python-random, the same as the Python launchers (seeds are below 2**53).
		const generator = runtime();
		(generator as unknown as { rng: Rng }).rng = new Rng(
			Number(random.getrandbits(53)),
		);
		// Every kind of GPU BrowserForge publishes: the launchers choose themselves between a real GPU
		// and the software renderer a host really draws with, as they did with fpgen.
		const fingerprint = generator.generate({
			browser: browserName(browser),
			os: osName(os),
			conditions: conditionsOf(merged),
			...(screen !== undefined && typeof screen === "object" ? { screen } : {}),
			device: DEVICE,
			gpu: "any",
		});
		return toFpgenShape(fingerprint);
	}

	trace(target: string, options: Record<string, any> = {}): TraceResult[] {
		const { browser, os, conditions, ...rest } = options;
		try {
			return (
				runtime()
					.trace(pathName(target), {
						browser: browserName(browser),
						os: osName(os),
						conditions: conditionsOf({ ...(conditions ?? {}), ...rest }),
						device: DEVICE,
						gpu: "any",
					})
					// A device with no value for the target (no WebGL, so no GPU) is no value to choose.
					.filter(([value]) => value !== null && value !== undefined)
					.map(([value, probability]) => ({
						value,
						probability,
						// Python's text for the value: 2**64 stays the float Python reads, 1.8446744073709552e+19.
						text: orjsonDumps(value, false),
					}))
			);
		} catch (error) {
			if (error instanceof InvalidNode) return [];
			throw error;
		}
	}
}

export function generate(
	options: Record<string, any> = {},
): Record<string, any> {
	return new Generator().generate(options);
}

export function trace(
	target: string,
	options: Record<string, any> = {},
): TraceResult[] {
	return new Generator().trace(target, options);
}

export function ensureModel(): void {
	// Constructing the shared generator loads and validates the model bundled with browserforge-js.
	runtime();
}

export function setModelDir(_directory: string): void {
	// BrowserForge uses BROWSERFORGE_DATA, else its bundled model.
}
