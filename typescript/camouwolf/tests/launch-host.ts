/**
 * Shared scaffolding for the launch-layer tests: a scratch camouwolf cache
 * (XDG_CACHE_HOME, set before any src module is imported -- INSTALL_DIR is
 * computed at import time), the fixture browser bundle, and the fixed host
 * scripts/golden/launch_golden.py records the goldens on.
 *
 * Import this module FIRST, then import src modules dynamically.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const FIXTURES = path.join(HERE, "fixtures", "launch");
export const BUNDLE = path.join(FIXTURES, "bundle");
export const BUNDLE_EXE = path.join(BUNDLE, "camouwolf");
/** The same bundle as a Pro build. */
export const PRO_EXE = path.join(FIXTURES, "pro-bundle", "camouwolf");

// Keep reading the installed BrowserForge data package. A caller can point
// BROWSERFORGE_DATA at a local release for model-backed tests.

export const SCRATCH = fs.mkdtempSync(
	path.join(os.tmpdir(), "camouwolf-launch-test-"),
);
process.env.XDG_CACHE_HOME = path.join(SCRATCH, "xdg-cache");
export const CACHE = path.join(SCRATCH, "xdg-cache", "camouwolf");
export const HOME = path.join(SCRATCH, "home");
fs.mkdirSync(HOME, { recursive: true });
for (const name of [
	"DISPLAY",
	"WAYLAND_DISPLAY",
	"CAMOUWOLF_EXECUTABLE_PATH",
	"CAMOUWOLF_GPU",
]) {
	delete process.env[name];
}

export const utils = await import("../src/utils.js");
export const fingerprints = await import("../src/fingerprints.js");
export const warnings = await import("../src/warnings.js");
export const addons = await import("../src/addons.js");
const { PRO } = await import("../src/pro.js");
const { Geolocation, Locale } = await import("../../core/src/locales.js");

/** Reassemble the chunked CAMOU_CONFIG_<n> env vars into the config. */
export function configOf(options: Record<string, any>): Record<string, any> {
	return JSON.parse(utils.camouConfigBlob(options));
}

/** The logical CPUs every test's host has. */
export const DEFAULT_CPU_COUNT = 16;

const deps = utils.utilsDeps;
// The launch reports the host's core count, and a Mac's GPU is drawn to fit
// it, so the identities a test draws depended on the machine running it (an
// Apple Silicon Mac needs 8 cores; CI runners have 4). Tests run as a 16-core
// host, restoreDeps() included; a test about the host's count sets it again.
// Twin of the host_cores fixture in python/camouwolf/tests/conftest.py.
deps.hostCpu = () => ({ cpuCount: DEFAULT_CPU_COUNT });
const ORIGINAL = { ...deps };
const ORIGINAL_ADDONS = { ...addons.addonsDeps };
const { servedGpus, acquire } = PRO;

/** Put every injection point back. */
export function restoreDeps(): void {
	Object.assign(deps, ORIGINAL);
	Object.assign(addons.addonsDeps, ORIGINAL_ADDONS);
	Object.assign(PRO, { servedGpus, acquire });
}

/** A Pro build's render farm serving `served`, and the lease it grants, with no
 * API: what scripts/golden/launch_golden.py records the Pro cases with. */
export function stubFarm(served: readonly string[]): void {
	PRO.servedGpus = async () => new Set(served);
	PRO.acquire = async (_build, _os, _key, request) =>
		({
			request,
			path: "/run/lease.json",
			renderPath: "/run/lease.render.json",
			grants: { gpu: { renderer: request?.persona[1] } },
		}) as any;
}

/** The `host` object of tests/golden/launch.json. */
export interface GoldenHost {
	cpuCount: number;
	canPin: boolean;
	display: [number, number];
	publicIp: string;
	geolocation: {
		language: string;
		region: string;
		script: string;
		longitude: number;
		latitude: number;
		timezone: string;
		accuracy: number;
	};
	hostGpu: [string, string] | null;
	farblingToken: string;
}

export const DEFAULT_HOST: GoldenHost = {
	cpuCount: DEFAULT_CPU_COUNT,
	canPin: true,
	display: [1920, 1080],
	publicIp: "203.0.113.7",
	geolocation: {
		language: "de",
		region: "DE",
		script: "Latn",
		longitude: 13.4105,
		latitude: 52.5244,
		timezone: "Europe/Berlin",
		accuracy: 25.5,
	},
	hostGpu: null,
	farblingToken: "00112233445566778899aabbccddeeff",
};

/**
 * The host every launch test runs against: what launchOptions() would read
 * from this machine, fixed. No display unless `hasDisplay`, no network, no
 * browser download, the fixture bundle as the installed browser.
 */
export function stubHost(
	osName: "lin" | "win" | "mac" = "lin",
	hasDisplay = false,
	host: GoldenHost = DEFAULT_HOST,
): void {
	deps.osName = () => osName;
	deps.installDir = () => CACHE;
	deps.environ = () => ({});
	addons.addonsDeps.addonsDir = path.join(CACHE, "addons");
	deps.warnIfPackageOutdated = () => undefined;
	deps.ensureBrowserProfileDir = () => undefined;
	deps.hostCpu = () => ({ cpuCount: host.cpuCount, canPinHost: host.canPin });
	deps.hasDisplay = () => hasDisplay;
	deps.largestDisplay = () => ({
		width: host.display[0],
		height: host.display[1],
	});
	deps.publicIp = async () => host.publicIp;
	deps.publicIpv6 = async () => null;
	deps.geoipAllowed = () => undefined;
	const geo = host.geolocation;
	deps.getGeolocation = async () =>
		new Geolocation(
			new Locale(geo.language, geo.region, geo.script),
			geo.longitude,
			geo.latitude,
			geo.timezone,
			geo.accuracy,
		);
	deps.hostGpu = async () => host.hostGpu;
	deps.farblingToken = () => host.farblingToken;
	deps.ensureCamouwolfInstalled = (async () => BUNDLE) as any;
	deps.installedVerStr = () => "152.0.7977.42-alpha.1";
	deps.launchPath = (() => BUNDLE_EXE) as any;
}

/** Run `fn` with warnings captured instead of printed. */
export async function quietly<T>(fn: () => Promise<T>): Promise<T> {
	const { result, error } = await warnings.recordWarnings(fn);
	if (error) throw error;
	return result as T;
}
