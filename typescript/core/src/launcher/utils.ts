/**
 * The pieces of a launcher's launch code that do not depend on its engine: a
 * config's merge, lookups and serialization, the virtual display tied to the
 * browser's close, and the driver a launch pins.
 *
 * TypeScript twin of python/core/src/launcher/utils.py, with the helpers
 * Python gets from orjson and the os module (configJson, chunkCodePoints,
 * isDir).
 */
import * as fs from "node:fs";
import { loadDataFile } from "../data.js";
import { InvalidPropertyType } from "../exceptions.js";
import { orjsonDumps, pyRepr } from "../pycompat.js";
import type { VirtualDisplay } from "../virtdisplay.js";
import { GpuDisplay, proveGpu } from "./gpudisplay.js";

type Config = Record<string, any>;

export type ListOrString = string | readonly string[];

/**
 * orjson.dumps(config): compact, UTF-8, insertion order. JavaScript has one
 * number type, so the Python int/float split is carried the way pycompat
 * carries it: a safe-integer number is an int, a bigint is an int beyond
 * 2**53, a PyFloat is an integral float, and any other number is a float.
 */
export function configJson(value: unknown): string {
	return orjsonDumps(value, false);
}

/** Slice `s` into chunks of `size` code points (Python str slicing). */
export function chunkCodePoints(s: string, size: number): string[] {
	// Fast path: no astral characters, so UTF-16 units == code points.
	if (!/[\ud800-\udfff]/.test(s)) {
		const out: string[] = [];
		for (let i = 0; i < s.length; i += size) out.push(s.slice(i, i + size));
		return out;
	}
	const cps = Array.from(s);
	const out: string[] = [];
	for (let i = 0; i < cps.length; i += size) {
		out.push(cps.slice(i, i + size).join(""));
	}
	return out;
}

export function isDir(p: string): boolean {
	try {
		return fs.statSync(p).isDirectory();
	} catch {
		return false;
	}
}

/**
 * Merges new keys/values from the source into the target, given that the key
 * does not exist in the target.
 */
export function mergeInto(target: Config, source: Config): void {
	for (const [key, value] of Object.entries(source)) {
		if (!(key in target)) target[key] = value;
	}
}

/** Checks if a domain is set in the config. */
export function isDomainSet(config: Config, ...properties: string[]): boolean {
	for (const prop of properties) {
		// A trailing . or : makes it a prefix
		if (prop.endsWith(".") || prop.endsWith(":")) {
			if (Object.keys(config).some((key) => key.startsWith(prop))) return true;
		} else if (prop in config) {
			return true;
		}
	}
	return false;
}

let timezones: ReadonlySet<string> | undefined;

/**
 * Throws unless ICU, which the browsers resolve `timezone` with, knows the
 * zone: a name in its list, spelled exactly, or a GMT offset. A browser given
 * any other answers in the host's zone or crashes without naming the value.
 */
export function validateTimezone(zone: string): void {
	timezones ??= new Set(
		loadDataFile<{ zones: string[] }>("timezones.json").zones,
	);
	if (
		timezones.has(zone) ||
		/^GMT[+-]([01]?[0-9]|2[0-3])(:?[0-5][0-9])?$/i.test(zone)
	) {
		return;
	}
	throw new InvalidPropertyType(
		`Invalid timezone ${pyRepr(zone)}: expected an IANA name, spelled exactly, such as 'Europe/Paris' or 'UTC'.`,
	);
}

/**
 * PID of the process that will spawn the browser (its children inherit the
 * CPU affinity set on it). Python's driver is a separate Node process;
 * playwright-core runs in this one.
 */
export function driverPid(): number {
	return process.pid;
}

/**
 * Playwright emulates four media features on every context it creates, whether
 * or not the caller asked: `colorScheme` defaults to "light" and reducedMotion /
 * forcedColors / contrast to their no-preference values. That is an override,
 * not a passthrough -- the page then reports it whatever the host is set to. The
 * JS API's `null` (Python's "no-override") is Playwright's own opt-out: it sends
 * no emulation at all and the browser answers from the host.
 */
export const STOCK_MEDIA_DEFAULTS = {
	colorScheme: null,
	reducedMotion: null,
	forcedColors: null,
	contrast: null,
} as const;

/** The headless modes NewBrowser and launchServer accept. */
export type Headless = boolean | "virtual" | "virtual-gpu";

/** The options of the display headless="virtual-gpu" starts. */
export interface GpuDisplayOptions {
	/** The GPU for headless="virtual-gpu": an index, a render or card node, a
	 * PCI address, vendor:device ids or a vendor name. Defaults to
	 * $<NAME>_GPU, or the host's only GPU. */
	gpu?: string | number;
	/** Fail the launch (the default) when the browser on the GPU display does
	 * not render on the GPU; false warns instead. */
	require_gpu?: boolean;
}

/**
 * Attaches the virtual display to the browser's cleanup, and on a GPU display
 * checks the browser renders on the GPU. (Python has an async and a sync
 * variant; playwright-core has one API.)
 */
export async function attachVirtualDisplay<T>(
	browser: T,
	virtualDisplay?: VirtualDisplay | null,
): Promise<T> {
	if (!virtualDisplay) return browser; // Skip if no virtual display is provided

	const target = browser as any;
	const originalClose = target.close.bind(target);

	target.close = async (...args: any[]) => {
		try {
			return await originalClose(...args);
		} finally {
			virtualDisplay.kill();
		}
	};
	// close() never runs on an unexpected disconnect/close, so wire teardown
	// directly too; kill() is idempotent.
	target.on?.(target.contexts ? "disconnected" : "close", () =>
		virtualDisplay.kill(),
	);
	target._virtualDisplay = virtualDisplay;

	if (virtualDisplay instanceof GpuDisplay) {
		try {
			await proveGpu(target, virtualDisplay);
		} catch (error) {
			await target.close();
			throw error;
		}
	}
	return browser;
}
