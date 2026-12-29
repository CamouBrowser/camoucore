/**
 * Launch-option assembly, the twin of utils.py: launchOptions() must return what
 * launch_options() does (tests/launch-golden.test.ts). `utilsDeps` holds what the
 * Python tests monkeypatch.
 */

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { inspect } from "node:util";
import { UAParser } from "ua-parser-js";
import { ensureModel } from "../../core/src/browserforge-model.js";
import * as cpuAffinity from "../../core/src/cpu_affinity.js";
import { hasDisplay, largestDisplay } from "../../core/src/display.js";
import {
	allowGeoip,
	geoipAllowed,
	getGeolocation,
} from "../../core/src/geolocation.js";
import {
	type ProxyConfig,
	ProxyHelper,
	publicIP,
	validIPv4,
	validIPv6,
} from "../../core/src/ip.js";
import {
	refuseOtherOs,
	standardIdentityOs,
} from "../../core/src/launcher/identity_os.js";
import {
	chunkCodePoints,
	configJson,
	type GpuDisplayOptions,
	type Headless,
	isDir,
	isDomainSet,
	type ListOrString,
	mergeInto,
	STOCK_MEDIA_DEFAULTS,
	validateTimezone,
} from "../../core/src/launcher/utils.js";
import { handleLocales } from "../../core/src/locales.js";
import {
	checkPassthrough,
	warnPassthrough,
} from "../../core/src/passthrough.js";
import { SCREEN_KEY, VirtualDisplay } from "../../core/src/virtdisplay.js";
import { addDefaultAddons, confirmPaths, type DefaultAddon } from "./addons.js";
import * as coherence from "./coherence.js";
import {
	applyDisplayProfile,
	type DisplayProfileOption,
} from "./display_profile.js";
import {
	InvalidOS,
	InvalidPropertyType,
	NonFirefoxFingerprint,
	UnknownIPLocation,
	UnknownProperty,
} from "./exceptions.js";
import {
	clampScreenToDisplay,
	clampWindowDimensions,
	clampWindowPosition,
	drawVoiceConfig,
	dropAudioSeed,
	fixHardwareConcurrency,
	fixNavigatorArch,
	followBaselineProtection,
	fromFpgen,
	fromPreset,
	generateFingerprint,
	generateRandomFontSubset,
	generateRandomVoiceSubset,
	getRandomPreset,
	identitySalt,
	identitySeed,
	loadOsFonts,
	raiseScreenToModernFloor,
	Screen,
	setCpuDefault,
	setMediaDevicesDefaults,
	targetOsFromPlatform,
	WINDOWS_11_MARKER_FONTS,
} from "./fingerprints.js";
import {
	enumerateGpus,
	GPU_PREFS,
	GpuDisplay,
	headlessRenderNode,
	selectGpu,
} from "./gpudisplay.js";
import {
	HEADLESS_SCREEN,
	machineClass,
	primaryDisplay,
	SOFTWARE,
} from "./host_machine.js";
import {
	addCanvasPlaceholder,
	type Gpu,
	hasCanvasPlaceholder,
	setWebgpu,
} from "./host_rendering.js";
import { type HumanizeSetting, normalize } from "./humanize.js";
import {
	proxyAuthEnv,
	proxyAuthInitScript,
	publicIPv6,
	socks5Auth,
} from "./ip.js";
import { type Managed, managedRequest } from "./managed.js";
import {
	HEADLESS_DESKTOP,
	INSTALL_DIR,
	LAUNCHER_CONSTANTS,
	OS_NAME,
	userCacheDir,
} from "./paths.js";
import {
	buildFile,
	effectiveVersionMin,
	ensureBrowserProfileDir,
	ensureCamoucatInstalled,
	getPath,
	installedVerStr,
	launchPath,
	resolvedPlaywrightVersionStr,
	selectedLaunchPath,
	Version,
	warnIfPackageOutdated,
} from "./pkgman.js";
import * as pro from "./pro.js";
import { openProfile } from "./pro-profile.js";
import { PRODUCT } from "./product.js";
import { ProxySession } from "./proxy_session.js";
import {
	comparePyStr,
	formatPyFloatRepr,
	isPlainObject,
	isPyError,
	PyFloat,
	pyRepr,
	pyStr,
	pyTruthy,
	pyTypeName,
	ValueError,
} from "./pycompat.js";
import {
	FallbackWarning,
	LeakWarning,
	loadWarnings,
	warn,
	warningText,
} from "./warnings.js";
import { firefoxGpus, sampleWebglForScreen, webglForGpu } from "./webgl.js";

export {
	attachVirtualDisplay,
	configJson,
	driverPid,
	type GpuDisplayOptions,
	type Headless,
	isDomainSet,
	mergeInto,
	STOCK_MEDIA_DEFAULTS,
} from "../../core/src/launcher/utils.js";

/** The value a persistent profile's prefs.js holds for `pref` (undefined when none). Mirrors Python's saved_pref. */
export function savedPref(
	profileDir: string | undefined,
	pref: string,
): unknown {
	if (!profileDir) return undefined;
	let text: string;
	try {
		text = fs.readFileSync(path.join(profileDir, "prefs.js"), "utf-8");
	} catch {
		return undefined;
	}
	const escaped = pref.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
	const m = new RegExp(`user_pref\\("${escaped}",\\s*(.+?)\\);`).exec(text);
	if (!m) return undefined;
	try {
		return JSON.parse(m[1]);
	} catch {
		return m[1];
	}
}

/** Write a toggle only when on, or to clear a persistent non-stock value. */
export function setTogglePref(
	prefs: Record<string, unknown>,
	pref: string,
	on: boolean,
	stock: unknown,
	toggled: unknown,
	profileDir: string | undefined,
): void {
	if (on) {
		prefs[pref] ??= toggled;
		return;
	}
	const saved = savedPref(profileDir, pref);
	if (saved !== undefined && saved !== stock) prefs[pref] ??= stock;
}

export type TargetOS = "mac" | "win" | "lin";
type EnvVars = Record<string, string | number | boolean>;

/** The OS names Camoucat takes, by target_os key. */
const OS_NAMES = { win: "windows", mac: "macos", lin: "linux" } as const;
export type OsName = (typeof OS_NAMES)[TargetOS];

// Camoucat preferences to cache previous pages and requests
export const CACHE_PREFS: Record<string, any> = LAUNCHER_CONSTANTS.cachePrefs;

// Behind a SOCKS5 proxy with proxy_dns "doh": names are resolved by DoH alone,
// at the resolver Firefox's own DoH rollout uses (docs/proxy-dns.md).
export const PROXY_DOH_PREFS: Record<string, any> =
	LAUNCHER_CONSTANTS.proxyDohPrefs;

/**
 * Whether the dynamic linker can find a system libavcodec, which Linux
 * Firefox loads for H.264 (as Python's ctypes.util.find_library('avcodec')).
 */
function hasSystemAvcodec(): boolean {
	for (const ldconfig of ["/sbin/ldconfig", "/usr/sbin/ldconfig", "ldconfig"]) {
		try {
			const out = execFileSync(ldconfig, ["-p"], {
				encoding: "utf-8",
				stdio: ["ignore", "pipe", "ignore"],
			});
			return /\blibavcodec\.so/.test(out);
		} catch {}
	}
	return true; // cannot tell: do not warn
}

// Prefs whose Firefox default differs between the Windows and Linux builds and
// that a page or the user can observe, at the Windows default (see
// WINDOWS_BEHAVIOUR_PREFS in the Python launcher for each one's reason).
export const WINDOWS_BEHAVIOUR_PREFS: Record<string, any> =
	LAUNCHER_CONSTANTS.windowsBehaviourPrefs;

/** Monitor pixels per CSS pixel of the window at the scale it renders at.
 * Linux reports the monitor in pixels at scale 1. On Windows and macOS the
 * host's own scaling is already in the bounds and is not known here, so 1. */
function physicalScale(
	config: Record<string, any>,
	prefs: Record<string, any> = {},
): number {
	if (utilsDeps.osName() !== "lin") return 1;
	// -1 is Firefox's "the system's".
	const pref = Number(prefs["layout.css.devPixelsPerPx"] ?? -1);
	return pref > 0 ? pref : Number(config["window.devicePixelRatio"] || 1);
}

/** The host OS in fonts.json / target_os terms ('mac', 'win', 'lin'). */
function hostOsKey(): TargetOS | null {
	return (
		({ darwin: "mac", win32: "win", linux: "lin" } as Record<string, TargetOS>)[
			process.platform
		] ?? null
	);
}

// navigator.storage.estimate().quota is not a constant: Gecko derives it from
// the disk. GetTemporaryStorageLimit() (dom/quota/ActorsParent.cpp) takes
// nsIFile::GetDiskCapacity() of the storage directory and halves it, then
// QuotaManager::GetGroupLimitForLimit() reports min(that / 5, 10 GiB) to the
// page -- so any disk of 100 GB or more reads back as exactly 10 GiB, and a
// smaller one as its own capacity / 10.
const QUOTA_FIXED_LIMIT_PREF = "dom.quotaManager.temporaryStorage.fixedLimit";
// The pref is a signed 32-bit int in KB. Any value above 50 GiB already reports
// the 10 GiB group cap, so clamping a multi-terabyte disk changes nothing a page
// can see.
const INT32_MAX = 2 ** 31 - 1;

/** shutil.disk_usage(path).total */
function diskTotal(p: string): number {
	const st = fs.statfsSync(p);
	return st.blocks * st.bsize;
}

/**
 * Half the capacity of the disk a stock Firefox profile would live on, in KB.
 *
 * That is the number Gecko's own GetTemporaryStorageLimit() would compute on
 * this machine, and it is what `dom.quotaManager.temporaryStorage.fixedLimit`
 * takes. The disk a stock profile lives on, not the one Playwright's throwaway
 * profile lands on: on a host whose temp directory is a tmpfs, that profile
 * sits on a RAM-sized volume no real Firefox profile would.
 */
function stockProfileDiskCapacityKb(): number | null {
	const home = os.homedir();
	let candidates: string[];
	const osName = utilsDeps.osName();
	if (osName === "win") {
		const appdata = process.env.APPDATA;
		candidates = [appdata ? path.join(appdata, "Mozilla") : home, home];
	} else if (osName === "mac") {
		candidates = [
			path.join(home, "Library", "Application Support", "Firefox"),
			home,
		];
	} else {
		candidates = [path.join(home, ".mozilla"), home];
	}

	for (const candidate of candidates) {
		// The directory only exists if Firefox has ever run here; walk up to the
		// first path that does, which is on the same filesystem anyway.
		let probe = candidate;
		while (!fs.existsSync(probe) && probe !== path.dirname(probe)) {
			probe = path.dirname(probe);
		}
		let total: number;
		try {
			total = utilsDeps.diskTotal(probe);
		} catch {
			continue;
		}
		if (total > 0) {
			return Math.min(Math.floor(Math.floor(total / 2) / 1024), INT32_MAX);
		}
	}
	return null;
}

/**
 * Injection points: everything launchOptions() reaches outside this module.
 * Mirrors the names the Python tests monkeypatch on camoucat.utils.
 */
export const utilsDeps = {
	osName: (): TargetOS => OS_NAME,
	machineClass,
	primaryDisplay,
	installDir: (): string => INSTALL_DIR,
	hostOsKey,
	diskTotal,
	stockProfileDiskCapacityKb,
	hasDisplay,
	largestDisplay,
	getScreenCons: (headless?: boolean) => getScreenCons(headless),
	print: (line: string): void => {
		process.stdout.write(`${line}\n`);
	},
	ensureBrowserProfileDir,
	ensureCamoucatInstalled,
	addDefaultAddons,
	confirmPaths,
	installedVerStr: () => installedVerStr(),
	effectiveVersionMin,
	resolvedPlaywrightVersionStr,
	getPath,
	launchPath,
	selectedLaunchPath,
	identitySalt,
	identitySeed,
	generateFingerprint: async (
		options: Parameters<typeof generateFingerprint>[0],
	): Promise<Record<string, any>> => {
		// fpgen's model is fetched on first use, like Python's.
		await ensureModel();
		return generateFingerprint(options);
	},
	fromFpgen,
	fromPreset,
	getRandomPreset,
	fixNavigatorArch,
	fixHardwareConcurrency,
	followBaselineProtection,
	clampScreenToDisplay,
	clampWindowDimensions,
	clampWindowPosition,
	raiseScreenToModernFloor,
	generateRandomFontSubset,
	generateRandomVoiceSubset,
	drawVoiceConfig,
	setMediaDevicesDefaults,
	selectGpu,
	headlessRenderNode,
	enumerateGpus: () => enumerateGpus(),
	// The WebGL draws read fpgen's model, fetched on first use like Python's.
	firefoxGpus: async (targetOs: string) => {
		await ensureModel();
		return firefoxGpus(targetOs);
	},
	webglForGpu: async (...args: Parameters<typeof webglForGpu>) => {
		await ensureModel();
		return webglForGpu(...args);
	},
	sampleWebglForScreen: async (
		...args: Parameters<typeof sampleWebglForScreen>
	) => {
		await ensureModel();
		return sampleWebglForScreen(...args);
	},
	publicIp: publicIP,
	publicIpv6: publicIPv6,
	getGeolocation,
	validateConfig: (config: Record<string, any>, p?: string | null) =>
		validateConfig(config, p),
	getEnvVars: (
		config: Record<string, any>,
		uaOs: string,
		p?: string | null,
		fontconfig?: boolean,
	) => getEnvVars(config, uaOs, p, fontconfig),
};

/*
 * Python-compatible serialisation helpers
 */

/**
 * json.dumps(value, ensure_ascii=True, separators=(',', ':')): compact, every
 * non-ASCII (and DEL) character \u-escaped, floats in Python's repr.
 */
export function pyJsonDumpsAscii(value: unknown): string {
	const encode = (v: unknown): string => {
		if (v === null || v === undefined) return "null";
		if (v === true) return "true";
		if (v === false) return "false";
		if (typeof v === "number") {
			if (Number.isInteger(v)) return String(v);
			if (Number.isNaN(v)) return "NaN";
			if (!Number.isFinite(v)) return v > 0 ? "Infinity" : "-Infinity";
			return formatPyFloatRepr(v);
		}
		if (typeof v === "bigint") return v.toString();
		if (v instanceof PyFloat) return formatPyFloatRepr(v.value);
		if (typeof v === "string") {
			return JSON.stringify(v).replace(
				/[\u007f-￿]/g,
				(c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`,
			);
		}
		if (Array.isArray(v)) return `[${v.map(encode).join(",")}]`;
		return `{${Object.entries(v as Record<string, unknown>)
			.map(([k, x]) => `${encode(k)}:${encode(x)}`)
			.join(",")}}`;
	};
	return encode(value);
}

/*
 * Environment
 */

/**
 * Generates a runtime fontconfig that resolves bundled font paths absolutely.
 * The bundled fonts.conf uses prefix="cwd" relative paths which break when
 * Playwright's working directory differs from the browser install directory.
 * Writes a patched copy to the platform cache dir (deterministic, only
 * regenerated when content changes). This must not live inside the versioned
 * browser bundle: the bundle is commonly baked into an image as root and run
 * as a non-root user, so it is read-only at launch time.
 */
function generateFontconfig(
	fontconfigPath: string,
	executablePath?: string | null,
	osDir?: string | null,
): string {
	// Beside the caller's own binary when they supplied one; see getEnvVars.
	const fontsDir = executablePath
		? path.join(path.dirname(executablePath), "fonts")
		: utilsDeps.getPath("fonts");

	// Which directories this identity's OS may see.
	//
	// fontconfig scans <dir> RECURSIVELY, so the parent must never be named: it
	// would make every other OS's files reachable by the renderer -- hidden by
	// the allowlist for direct lookups, but still candidates for glyph fallback.
	//
	// The bundle stores each face ONCE, in a directory named for the set of
	// OSes that use it (L, M, W, LM, LW, MW, LMW) -- see browser/bundle/fonts/groups.json
	// and docs/FONTS.md in daijro/camoucat. An OS reads the groups its letter appears
	// in, so nothing has to be hidden after the fact.
	let scanDirs: string[] = [];
	const groupsPath = path.join(fontsDir, "groups.json");
	const osKey = (
		{ linux: "lin", macos: "mac", windows: "win" } as Record<string, string>
	)[osDir ?? ""];
	if (osKey && fs.existsSync(groupsPath)) {
		try {
			const parsed = JSON.parse(fs.readFileSync(groupsPath, "utf-8"));
			const readBy: string[] = parsed?.readBy?.[osKey] ?? [];
			scanDirs = readBy
				.map((g) => path.join(fontsDir, g))
				.filter((d) => isDir(d));
		} catch {
			scanDirs = [];
		}
	}
	if (!scanDirs.length) {
		// Older bundles ship fonts/<os>/ with each OS's set duplicated in full.
		if (osDir && isDir(path.join(fontsDir, osDir))) {
			scanDirs = [path.join(fontsDir, osDir)];
		} else {
			scanDirs = [fontsDir];
		}
	}

	const fontsConfSrc = path.join(fontconfigPath, "fonts.conf");
	let confContent = fs.readFileSync(fontsConfSrc, "utf-8");
	confContent = confContent.replace(
		'<dir prefix="cwd">fonts</dir>',
		scanDirs.map((d) => `<dir>${d}</dir>`).join("\n\t"),
	);

	// INSTALL_DIR is Product.cacheDir; see paths.ts.
	const cacheDir = path.join(utilsDeps.installDir(), "fontconfig");
	fs.mkdirSync(cacheDir, { recursive: true });

	const contentHash = createHash("sha256")
		.update(confContent)
		.digest("hex")
		.slice(0, 12);
	const runtimeConf = path.join(cacheDir, `fonts-${contentHash}.conf`);
	if (!fs.existsSync(runtimeConf)) {
		fs.writeFileSync(runtimeConf, confContent);
	}
	return runtimeConf;
}

/**
 * Warn when a caller's own binary is older than their Playwright needs.
 *
 * A managed install below the floor is simply upgraded (pkgman resolves it),
 * but `executable_path` deliberately bypasses that. That leaves the one
 * pairing nothing checks: an old build driven by Playwright >= 1.61, which
 * sends viewport fields the older Juggler schema rejects. Warns rather than
 * raises: the default no-viewport path still works on an old build. A build
 * with no version.json beside it tells us nothing, so it is left alone.
 */
export function warnIfExecutablePredatesPlaywright(
	executablePath?: string | null,
): void {
	if (!executablePath) return;
	let installed: Version;
	try {
		installed = Version.fromPath(path.dirname(executablePath));
	} catch {
		return;
	}

	const required = utilsDeps.effectiveVersionMin();
	if (!installed.lessThan(required)) return;

	warn(
		`The Camoucat build at ${executablePath} is ${installed.build}, but Playwright ` +
			`${utilsDeps.resolvedPlaywrightVersionStr()} needs at least ${required.build}. ` +
			"Contexts created with an explicit viewport will fail with " +
			'"Protocol error (Browser.setDefaultViewport)". Update the build, or pin ' +
			"playwright<1.61.",
		"RuntimeWarning",
	);
}

/**
 * Pass the launcher's Firefox prefs to browser/settings/camoucat.cfg, which applies them
 * at STARTUP (CAMOU_PREFS_1..N, chunked like CAMOU_CONFIG).
 *
 * Playwright's non-persistent launch writes no user.js: firefoxUserPrefs only
 * reach the browser at runtime, through juggler's Browser.enable, after
 * startup. Anything Gecko reads during startup therefore raced or never
 * applied.
 */
export function getPrefEnvVars(
	prefs: Record<string, any>,
): Record<string, string> {
	if (!prefs || !Object.keys(prefs).length) return {};
	// ASCII only: on Windows autoconfig's getenv() reads the environment through
	// the ANSI code page, which would mangle a raw UTF-8 pref value (\u escapes
	// survive it and JSON.parse restores them).
	const data = pyJsonDumpsAscii(prefs);
	const chunkSize = utilsDeps.osName() === "win" ? 2047 : 32767;
	const out: Record<string, string> = {};
	chunkCodePoints(data, chunkSize).forEach((chunk, i) => {
		out[`CAMOU_PREFS_${i + 1}`] = chunk;
	});
	return out;
}

/**
 * Gets the environment variables for Camoucat: the chunked CAMOU_CONFIG, plus
 * the Linux fontconfig pointer.
 *
 * `executablePath` is the caller's own executable, when they supplied one. The
 * bundled fontconfig is read from beside that binary rather than from the
 * managed install, the same way loadProperties() treats properties.json.
 */
export function getEnvVars(
	configMap: Record<string, any>,
	userAgentOs: string,
	executablePath?: string | null,
	/** false leaves the host's own fontconfig, for a passthrough launch. */
	fontconfig = true,
): EnvVars {
	const envVars: EnvVars = {};
	const configStr = configJson(configMap);

	// Split the config into chunks
	const osName = utilsDeps.osName();
	const chunkSize = osName === "win" ? 2047 : 32767;
	chunkCodePoints(configStr, chunkSize).forEach((chunk, i) => {
		envVars[`CAMOU_CONFIG_${i + 1}`] = chunk;
	});

	if (osName === "lin" && fontconfig) {
		// https://github.com/coryking/camoufox/commit/f21eeb2850a74cc104fb57e17e0a2fa27b7a2a28
		// Thanks @coryking
		const directoryMap: Record<string, string> = {
			lin: "linux",
			mac: "macos",
			win: "windows",
		};
		const osDir = directoryMap[userAgentOs] ?? userAgentOs;

		// v150+ uses "fontconfig/" (matching the Go launcher); older bundles
		// shipped "fontconfigs/".
		const bundlePath = (...parts: string[]): string =>
			executablePath
				? path.join(path.dirname(executablePath), ...parts)
				: utilsDeps.getPath(path.join(...parts));

		let fontconfigPath = bundlePath("fontconfig", osDir);
		if (!fs.existsSync(path.join(fontconfigPath, "fonts.conf"))) {
			fontconfigPath = bundlePath("fontconfigs", osDir);
		}

		if (!fs.existsSync(path.join(fontconfigPath, "fonts.conf"))) {
			const err = new Error(
				`fonts.conf not found in ${fontconfigPath}!  Something ain't right with your camoucat bundle.`,
			);
			err.name = "FileNotFoundError";
			throw err;
		}

		envVars.FONTCONFIG_FILE = generateFontconfig(
			fontconfigPath,
			executablePath,
			osDir,
		);
	}

	return envVars;
}

interface PropertyEntry {
	property: string;
	type: string;
	removed?: string;
	min?: number;
}

/**
 * Loads the properties.json file: property -> its entry. An entry with a
 * "removed" field is a key the browser no longer reads; it stays declared so
 * that older libraries, which reject undeclared keys, still launch.
 */
function loadProperties(
	executablePath?: string | null,
): Record<string, PropertyEntry> {
	const propFile = executablePath
		? buildFile(executablePath, "properties.json")
		: utilsDeps.getPath("properties.json");
	const propDict: PropertyEntry[] = JSON.parse(
		fs.readFileSync(propFile, "utf-8"),
	);
	const out: Record<string, PropertyEntry> = {};
	for (const prop of propDict) out[prop.property] = prop;
	return out;
}

/** True when CAMOUCAT_STRICT_CONFIG asks validateConfig to reject unknown keys. */
export function strictConfig(): boolean {
	const value = (PRODUCT.getenv("STRICT_CONFIG") ?? "").trim().toLowerCase();
	return !["", "0", "false", "no"].includes(value);
}

/**
 * Validates the config map against the build's properties.json, and lifts a
 * numeric value below its declared `min` up to it.
 *
 * A key the build does not declare is reported and skipped, so a newer library
 * still launches an older build. With CAMOUCAT_STRICT_CONFIG=1 it throws
 * UnknownProperty instead: CI sets it against the newest release, so the
 * launcher cannot ship a writer for a key no released browser reads.
 */
export function validateConfig(
	configMap: Record<string, any>,
	executablePath?: string | null,
): void {
	const properties = loadProperties(executablePath);
	const strict = strictConfig();

	for (const [key, value] of Object.entries(configMap)) {
		const entry = properties[key];
		if (!entry) {
			if (strict) {
				throw new UnknownProperty(
					`Unknown property '${key}': this Camoucat build reads no such config key ` +
						`(${PRODUCT.envVar("STRICT_CONFIG")} is set).`,
				);
			}
			if (key === "voices:speechd") {
				LeakWarning.warn(loadWarnings().voices_unread);
			}
			utilsDeps.print(`Skipping unknown patch ${key} : ${pyStr(value)}`);
			continue; // Property not supported by this browser version; skip silently
		}
		if (entry.removed !== undefined) {
			utilsDeps.print(
				`Skipping ${key}: removed in ${entry.removed}, it has no effect`,
			);
			continue;
		}
		const expectedType = entry.type;
		if (!validateType(value, expectedType)) {
			throw new InvalidPropertyType(
				`Invalid type for property ${key}. Expected ${expectedType}, got ${pyTypeName(value)}`,
			);
		}

		if (entry.min !== undefined) {
			const n = value instanceof PyFloat ? value.value : Number(value);
			if (n < entry.min) configMap[key] = entry.min;
		}

		if (key === "timezone") {
			validateTimezone(value);
		}
		if (key === "voices:speechd") {
			validateSpeechdVoices(value);
		}
		if (key === "voices") {
			validateVoices(value);
		}
	}
}

interface LaunchRule {
	target?: string[];
	host?: string[];
	prefs?: Record<string, any>;
	env?: Record<string, string>;
	envPaths?: Record<string, string>;
	envPathsOptional?: Record<string, string>;
	envFromConfig?: Record<string, string>;
	config?: Record<string, any>;
	fontAliases?: { add: Record<string, string[]>; with?: string[] }[];
	ldPreload?: string[];
	envCacheDirs?: Record<string, string>;
	exclusive?: boolean;
	warn?: string;
}

/**
 * Applies the prefs and environment variables the build declares in its
 * launch.json. A build that needs a pref or variable set at launch for a
 * feature it compiles in says so there, so the launcher needs no knowledge of
 * any particular build. Most builds ship no launch.json.
 *
 * Each rule may restrict itself to identity OSes (`target`) and host OSes
 * (`host`), both in 'win'/'mac'/'lin' terms. `env` sets variables verbatim,
 * `envPaths` to a file relative to the build's directory, which must exist,
 * `envPathsOptional` likewise but only when the file exists, and
 * `envFromConfig` to the value of a config key when the identity has one.
 * `config` sets config keys. `fontAliases` adds, for each family the font list
 * has, the names a page can also ask that OS for ({"Arial": ["Arial Black"]}):
 * the list blocks a name it lacks. It is a list of {`add`, `with`}, where
 * `with`, if given, names families of which the list must have one.
 * `ldPreload` appends each build-relative
 * library that exists to LD_PRELOAD (appended, never replacing one the
 * caller has), and `envCacheDirs` points each variable at a per-user cache
 * directory of that name, created on demand. A pref or config key the caller
 * set, or a variable already in the environment, is never replaced.
 *
 * An `exclusive` rule owns its variables: where it does not apply they are
 * removed from the environment, the caller's included, so a feature meant for
 * one target/host pairing cannot leak into another through an inherited
 * variable. A rule's `warn` is emitted as a RuntimeWarning when it applies.
 */
export function applyLaunchRules(
	targetOs: string,
	config: Record<string, any>,
	firefoxUserPrefs: Record<string, any>,
	userPrefKeys: Set<string>,
	env: Record<string, any>,
	executablePath?: string | null,
): void {
	const launchFile = executablePath
		? buildFile(executablePath, "launch.json")
		: utilsDeps.getPath("launch.json");
	if (!fs.existsSync(launchFile)) return;
	const rules: LaunchRule[] =
		JSON.parse(fs.readFileSync(launchFile, "utf-8")).rules ?? [];

	const hostOs = utilsDeps.hostOsKey();
	const applies = (rule: LaunchRule): boolean =>
		!(rule.target && !rule.target.includes(targetOs)) &&
		!(rule.host && !(hostOs && rule.host.includes(hostOs)));
	const owned = (rule: LaunchRule): string[] => [
		...Object.keys(rule.env ?? {}),
		...Object.keys(rule.envPaths ?? {}),
		...Object.keys(rule.envPathsOptional ?? {}),
		...Object.keys(rule.envFromConfig ?? {}),
		...Object.keys(rule.envCacheDirs ?? {}),
	];

	const matched = rules.filter(applies);
	const claimed = new Set(matched.flatMap(owned));
	for (const rule of rules) {
		if (!rule.exclusive || applies(rule)) continue;
		for (const key of owned(rule)) {
			if (!claimed.has(key)) delete env[key];
		}
	}

	for (const rule of matched) {
		if (rule.warn) warn(String(rule.warn), "RuntimeWarning");
		for (const [key, value] of Object.entries(rule.prefs ?? {})) {
			if (!userPrefKeys.has(key)) firefoxUserPrefs[key] = value;
		}
		for (const [key, value] of Object.entries(rule.env ?? {})) {
			if (!(key in env)) env[key] = value;
		}
		for (const [key, relative] of Object.entries(rule.envPaths ?? {})) {
			if (key in env) continue;
			const resolved = path.join(path.dirname(launchFile), relative);
			if (!fs.existsSync(resolved)) {
				throw new Error(
					`${launchFile} needs ${resolved} for ${key}, and it does not exist.`,
				);
			}
			env[key] = resolved;
		}
		for (const [key, relative] of Object.entries(rule.envPathsOptional ?? {})) {
			const resolved = path.join(path.dirname(launchFile), relative);
			if (!(key in env) && fs.existsSync(resolved)) env[key] = resolved;
		}
		for (const [key, value] of Object.entries(rule.config ?? {})) {
			if (!(key in config)) config[key] = value;
		}
		for (const { add, with: needs } of rule.fontAliases ?? []) {
			const fonts: string[] = config.fonts ?? [];
			if (needs && !needs.some((family) => fonts.includes(family))) continue;
			const added = Object.entries(add).flatMap(([family, names]) =>
				fonts.includes(family) ? names : [],
			);
			if (added.length) config.fonts = [...new Set([...fonts, ...added])];
		}
		// `env` is the caller's environment (a copy of process.env by default)
		// and is spread last into the launch environment, so appending here is
		// what keeps an LD_PRELOAD someone already has.
		for (const relative of rule.ldPreload ?? []) {
			const resolved = path.join(path.dirname(launchFile), relative);
			const preload = env.LD_PRELOAD ? String(env.LD_PRELOAD) : "";
			if (fs.existsSync(resolved) && !preload.split(":").includes(resolved)) {
				env.LD_PRELOAD = preload ? `${preload}:${resolved}` : resolved;
			}
		}
		for (const [key, name] of Object.entries(rule.envCacheDirs ?? {})) {
			if (key in env) continue;
			const cacheDir = userCacheDir(`${PRODUCT.name}-${name}`);
			fs.mkdirSync(cacheDir, { recursive: true });
			env[key] = cacheDir;
		}
		for (const [key, configKey] of Object.entries(rule.envFromConfig ?? {})) {
			if (configKey in config && !(key in env)) {
				env[key] = pyStr(config[configKey]);
			}
		}
	}
}

/**
 * Validates the type of the value. (Python's bool is an int, so a boolean
 * passes the numeric checks there, and here.)
 */
export function validateType(value: any, expectedType: string): boolean {
	if (value instanceof PyFloat) {
		// A Python float: int/uint only when it is integral (float.is_integer()).
		const v = value.value;
		if (expectedType === "double") return true;
		if (expectedType === "int") return Number.isInteger(v);
		if (expectedType === "uint") return Number.isInteger(v) && v >= 0;
		return false;
	}
	const isInt =
		typeof value === "boolean" ||
		typeof value === "bigint" ||
		(typeof value === "number" && Number.isInteger(value));
	switch (expectedType) {
		case "str":
			return typeof value === "string";
		case "int":
			return isInt;
		case "uint":
			return isInt && Number(value) >= 0;
		case "double":
			return typeof value === "number" || isInt;
		case "bool":
			return typeof value === "boolean";
		case "array":
			return Array.isArray(value);
		case "dict":
			return (
				typeof value === "object" && value !== null && !Array.isArray(value)
			);
		default:
			return false;
	}
}

// The five fields MaskConfig::MVoices() requires of every `voices` entry. It
// skips anything missing one of them, so a bare "Name:lang:type" string or a
// half-filled object registers nothing -- and a voice list that registers
// nothing leaves the host's native voices exposed (#731).
const VOICE_FIELDS = [
	"lang",
	"name",
	"voiceUri",
	"isDefault",
	"isLocalService",
] as const;

/**
 * Validates that every `voices` entry is a complete voice object.
 */
export function validateVoices(voices: any): void {
	if (!Array.isArray(voices)) {
		throw new InvalidPropertyType(
			`Invalid type for property voices. Expected array, got ${pyTypeName(voices)}`,
		);
	}
	voices.forEach((voice, index) => {
		if (typeof voice !== "object" || voice === null || Array.isArray(voice)) {
			throw new InvalidPropertyType(
				`Invalid voices[${index}]: expected an object with ` +
					`{${VOICE_FIELDS.join(", ")}}, got ${pyTypeName(voice)} ` +
					`(${pyRepr(voice)}). Camoucat needs full voice objects, not names.`,
			);
		}
		const missing = VOICE_FIELDS.filter((field) => !(field in voice));
		if (missing.length) {
			throw new InvalidPropertyType(
				`Invalid voices[${index}]: missing ${missing.join(", ")}. ` +
					`Every voice needs {${VOICE_FIELDS.join(", ")}}.`,
			);
		}
	});
}

/**
 * Validates a `voices:speechd` grid: {"languages": [[name, lang], ...],
 * "variants": [name, ...]}, the shape MaskConfig::MSpeechdVoices() expands.
 */
export function validateSpeechdVoices(grid: any): void {
	const { languages, variants } = grid ?? {};
	const ok =
		Array.isArray(languages) &&
		languages.every(
			(e: unknown) =>
				Array.isArray(e) &&
				e.length === 2 &&
				e.every((x) => typeof x === "string"),
		) &&
		Array.isArray(variants) &&
		variants.every((v: unknown) => typeof v === "string");
	if (!ok) {
		throw new InvalidPropertyType(
			'Invalid voices:speechd: expected {"languages": [[name, lang], ...], "variants": [name, ...]}',
		);
	}
}

/**
 * Gets the OS from the config if the user agent is set, otherwise returns the
 * OS of the current system.
 */
export function getTargetOs(config: Record<string, any>): TargetOS {
	if (config["navigator.userAgent"]) {
		return determineUaOs(config["navigator.userAgent"]);
	}
	return utilsDeps.osName();
}

/**
 * Determines the OS from the user agent string.
 */
export function determineUaOs(userAgent: string): TargetOS {
	// Python's ua_parser answers "Other" rather than nothing for an
	// unrecognised UA, so its `raise` never fires and "lin" is what runs.
	const parsed = new UAParser(userAgent).getOS().name || "Other";
	// ua-parser-js reports "macOS"; the Python ua_parser reports "Mac OS X".
	if (parsed.startsWith("Mac") || parsed.startsWith("macOS")) return "mac";
	if (parsed.startsWith("Windows")) return "win";
	return "lin";
}

/**
 * Determines a sane viewport size for Camoucat if being ran in headful mode.
 *
 * Bounds are CSS pixels, the unit Firefox lays its windows out in -- see
 * display.ts for why that differs from the monitor's physical size.
 */
export function getScreenCons(headless?: boolean): Screen | null {
	if (headless === true) {
		return null; // Skip if headless
	}
	const display = utilsDeps.largestDisplay();
	if (display === null) {
		return null; // Skip if the display can't be probed
	}
	return new Screen({ maxWidth: display.width, maxHeight: display.height });
}

/**
 * Updates the fonts for the target OS.
 */
function updateFonts(config: Record<string, any>, targetOs: string): void {
	const fonts = [...loadOsFonts()[targetOs]];

	// Merge with existing fonts (np.unique sorts)
	if ("fonts" in config) {
		config.fonts = [...new Set([...fonts, ...config.fonts])].sort(comparePyStr);
	} else {
		config.fonts = fonts;
	}
}

/**
 * Asserts that the passed fingerprint is a valid Firefox fingerprint, and
 * warns that passing one is not recommended.
 */
function checkCustomFingerprint(fingerprint: Record<string, any>): void {
	const userAgent = fingerprint?.navigator?.userAgent || "";
	const browserName = parseUaFamily(userAgent);
	if (browserName !== "Firefox") {
		throw new NonFirefoxFingerprint(
			`"${browserName}" fingerprints are not supported in Camoucat. ` +
				"Using fingerprints from a browser other than Firefox WILL lead to detection. " +
				"If this is intentional, pass `i_know_what_im_doing=True`.",
		);
	}

	LeakWarning.warn(loadWarnings().custom_fingerprint, false);
}

/** ua_parser.user_agent_parser.ParseUserAgent(ua)['family']. */
function parseUaFamily(userAgent: string): string {
	const name = new UAParser(userAgent).getBrowser().name;
	if (!name) return "Other";
	// ua-parser-js and uap-core name a few browsers differently.
	const map: Record<string, string> = {
		"Mobile Firefox": "Firefox Mobile",
		"Mobile Chrome": "Chrome Mobile",
		"Mobile Safari": "Mobile Safari",
	};
	return map[name] ?? name;
}

/**
 * general.cpu_identity for the identity's CPU: 0 compute as the host, 1 Intel
 * x86, 2 AMD x86, 3 ARM64 (every ARM64 CPU computes alike).
 */
export function cpuIdentityPref(config: Record<string, any>): number {
	const arch = config["cpu:arch"] ?? null;
	const maker = config["cpu:manufacturer"] ?? null;
	const table: Record<string, number> = LAUNCHER_CONSTANTS.cpuIdentityPref;
	if (arch === "arm") return table.arm;
	if (arch !== "x86" && arch !== null) return 0;
	const key = `x86/${pyStr(maker)}`;
	return Object.hasOwn(table, key) ? table[key] : 0;
}

/**
 * media.libvpx.realtime_only: Firefox builds libvpx realtime-only for Windows
 * and Linux on ARM64 (not macOS), which changes the WebCodecs VP8/VP9 encoders'
 * output and rejects quality-mode VP8 outright.
 */
export function vpxRealtimeOnly(
	config: Record<string, any>,
	targetOs: string,
): boolean {
	return (
		config["cpu:arch"] === "arm" && (targetOs === "win" || targetOs === "lin")
	);
}

const CPU_OS_NAMES: Record<string, string> = {
	windows: "win",
	macos: "mac",
	linux: "lin",
};

/**
 * The OSes a machine with this CPU can run, among those asked for, as
 * utils._os_for_cpu. Throws ValueError when the CPU is malformed or none of
 * them can. With no OS asked for, only OSes with a GPU fpgen recorded beside
 * such a CPU are drawn: an ARM identity is a Mac, or Linux rendering with
 * llvmpipe, until Windows-on-ARM or Linux-on-ARM GPUs are recorded.
 */
export async function osForCpu(
	cpu: unknown,
	osValue: ListOrString | null | undefined,
): Promise<ListOrString> {
	const asked =
		typeof osValue === "string"
			? [osValue]
			: osValue?.length
				? [...osValue]
				: Object.keys(CPU_OS_NAMES);
	checkValidOs(asked);
	const errors: string[] = [];
	const fits: string[] = [];
	for (const name of asked) {
		let resolved: Record<string, string>;
		try {
			resolved = coherence.resolveCpu(cpu, CPU_OS_NAMES[name]);
		} catch (e) {
			if (!(e instanceof ValueError)) throw e;
			errors.push(e.message);
			continue;
		}
		if (osValue === null || osValue === undefined) {
			const gpus = await utilsDeps.firefoxGpus(CPU_OS_NAMES[name]);
			if (
				!gpus.some(([, r]) =>
					coherence.gpuFitsCpu(
						r,
						CPU_OS_NAMES[name],
						resolved["cpu:arch"],
						resolved["cpu:manufacturer"],
					),
				)
			) {
				errors.push(`fpgen has recorded no ${name} GPU beside that CPU`);
				continue;
			}
		}
		fits.push(name);
	}
	if (!fits.length) {
		throw new ValueError(
			`cpu=${pyRepr(cpu)}: ${[...new Set(errors)].join("; ")}`,
		);
	}
	return fits.length === 1 ? fits[0] : fits;
}

/**
 * Checks if the target OS is valid.
 */
export function checkValidOs(osValue: ListOrString): void {
	if (typeof osValue !== "string") {
		for (const osName of osValue) checkValidOs(osName);
		return;
	}
	// Assert that the OS is lowercase (str.islower(): has a cased char, none upper)
	if (
		!(osValue !== osValue.toUpperCase() && osValue === osValue.toLowerCase())
	) {
		throw new InvalidOS(`OS values must be lowercase: '${osValue}'`);
	}
	// Assert that the OS is supported by Camoucat
	if (!["windows", "macos", "linux"].includes(osValue)) {
		throw new InvalidOS(`Camoucat does not support the OS: '${osValue}'`);
	}
}

/**
 * Sets a new key/value into the target, given that the key does not exist.
 */
export function setInto(
	target: Record<string, any>,
	key: string,
	value: any,
): void {
	if (!(key in target)) target[key] = value;
}

/** The host of a SOCKS5 proxy, or null when `proxy` is not one. */
/** Whether a Playwright proxy server is an HTTP(S) proxy (a bare host:port is one), which carries no UDP. */
export function proxyCarriesNoUdp(server: string): boolean {
	const scheme = server.includes("://")
		? server.split("://", 1)[0].toLowerCase()
		: "http";
	return scheme === "http" || scheme === "https";
}

export function socks5Host(
	proxy: ProxyConfig | undefined | null,
): string | null {
	if (!proxy) {
		return null;
	}
	let url: URL;
	try {
		url = new URL(String(proxy.server ?? ""));
	} catch {
		return null;
	}
	// URL keeps the brackets of an IPv6 host; Python's urlsplit drops them.
	return url.protocol === "socks5:"
		? url.hostname.replace(/^\[|\]$/g, "")
		: null;
}

/**
 * Who resolves the names a proxied browser visits (docs/proxy-dns.md).
 *
 * "exit", the default: the proxy is given names. "doh", behind a SOCKS5 proxy
 * only: the browser, by DoH through the proxy, as a Firefox at the exit
 * resolves its own; it gets HTTPS records, so it sends ECH where that Firefox
 * does and starts HTTP/3 on the first connection, and the proxy is given
 * addresses. With "exit" HTTP/3 starts once the origin's Alt-Svc is known.
 * "exit" is the default because every SOCKS5 proxy can do it: one that
 * refuses the DoH host leaves "doh" with no resolver, and every page fails.
 * HTTP/3 needs a proxy that grants UDP ASSOCIATE, and a Camoucat newer than
 * 159.0-beta.52. An HTTP proxy is always given names.
 */
export async function applyProxyDns(
	proxyDns: string | undefined | null,
	proxy: ProxyConfig | undefined | null,
	config: Record<string, any>,
	firefoxUserPrefs: Record<string, any>,
	exitLookedUp: boolean,
): Promise<void> {
	if (proxyDns != null && proxyDns !== "doh" && proxyDns !== "exit") {
		throw new ValueError(
			`proxy_dns must be 'doh' or 'exit', not ${JSON.stringify(proxyDns)}.`,
		);
	}
	const host = socks5Host(proxy);
	if (host === null) {
		if (proxyDns === "doh") {
			throw new ValueError("proxy_dns='doh' needs a socks5:// proxy.");
		}
		return;
	}
	if (proxyDns !== "doh") {
		return;
	}
	mergeInto(firefoxUserPrefs, PROXY_DOH_PREFS);
	// The proxy's own name cannot be asked through the proxy.
	if (!(validIPv4(host) || validIPv6(host))) {
		setInto(firefoxUserPrefs, "network.trr.excluded-domains", host);
	}
	// The browser picks the address now, so it has to know whether the exit
	// can reach an IPv6 one. Asked only of an exit the launch looks up (geoip).
	if (
		exitLookedUp &&
		!("network:ipv4Only" in config) &&
		!("webrtc:ipv6" in config) &&
		(await utilsDeps.publicIpv6(ProxyHelper.asString(proxy as ProxyConfig))) ===
			null
	) {
		config["network:ipv4Only"] = true;
	}
}

/**
 * Whether this host has a public IPv6 address that geolocates where the IPv4
 * identity does. Warns when it has one that does not.
 */
async function keepsIPv6(
	geoConfig: Record<string, any>,
	geoipDb: string | undefined,
	iKnowWhatImDoing: boolean,
): Promise<boolean> {
	const ipv6 = await utilsDeps.publicIpv6();
	if (ipv6 === null) {
		return false;
	}
	let ipv6Config: Record<string, any> = {};
	try {
		ipv6Config = (await utilsDeps.getGeolocation(ipv6, geoipDb)).asConfig();
	} catch (error) {
		if (!(error instanceof UnknownIPLocation)) {
			throw error;
		}
	}
	if (
		["timezone", "locale:region"].every(
			(key) => ipv6Config[key] === geoConfig[key],
		)
	) {
		return true;
	}
	LeakWarning.warn(loadWarnings().ipv6_elsewhere, iKnowWhatImDoing);
	return false;
}

/**
 * Warns for each coherence violation the launch left in place because the
 * caller set the values involved. Camoucat does not overwrite what the caller
 * passed, but an identity no real machine presents is detectable, and a caller
 * that records its identities needs to know that it holds one (#956).
 */
function warnKeptIncoherent(violations: coherence.Violation[]): void {
	for (const violation of violations) {
		if (!violation.kept?.length) continue;
		const keys = violation.kept.join(", ");
		warn(
			loadWarnings()
				.caller_value_incoherent.replaceAll("{keys}", keys)
				.replace("{detail}", () => violation.detail),
			"LeakWarning",
		);
	}
}

/**
 * Warns the user if they are manually setting properties that Camoucat already
 * sets internally.
 */
function warnManualConfig(config: Record<string, any>): void {
	// Manual locale setting
	if (
		isDomainSet(
			config,
			"navigator.language",
			"headers.Accept-Language",
			"locale:",
		)
	) {
		LeakWarning.warn(loadWarnings().locale, false);
	}
	// Manual geolocation and timezone setting
	if (isDomainSet(config, "geolocation:", "timezone")) {
		LeakWarning.warn(loadWarnings().geolocation, false);
	}
	// Manual User-Agent setting
	if (isDomainSet(config, "headers.User-Agent")) {
		LeakWarning.warn(loadWarnings()["header-ua"], false);
	}
	// Manual navigator setting
	if (isDomainSet(config, "navigator.")) {
		LeakWarning.warn(loadWarnings().navigator, false);
	}
	// Touchscreen digitizer spoofing. Called out separately from the blanket
	// navigator warning because the knock-on effects reach past navigator into
	// CSS pointer media queries and the TouchEvent interfaces.
	if (isDomainSet(config, "navigator.maxTouchPoints")) {
		LeakWarning.warn(loadWarnings().max_touch_points, false);
	}
	if (pyTruthy(config.instantAnimations)) {
		LeakWarning.warn(loadWarnings().instant_animations, false);
	}
	// Manual screen/window setting
	if (isDomainSet(config, "screen.", "window.", "document.body.")) {
		LeakWarning.warn(loadWarnings().viewport, false);
	}
}

const WINDOW_DIM_KEYS = [
	"window.outerWidth",
	"window.outerHeight",
	"window.innerWidth",
	"window.innerHeight",
];

/** The CAMOU_CONFIG chunks of a set of launch options, reassembled in order. */
export function camouConfigBlob(fromOptions: Record<string, any>): string {
	const env: Record<string, any> = fromOptions.env ?? {};
	return Object.entries(env)
		.filter(([k]) => k.startsWith("CAMOU_CONFIG_"))
		.map(
			([k, v]) =>
				[
					Number.parseInt(k.slice(k.lastIndexOf("_") + 1), 10),
					String(v),
				] as const,
		)
		.sort((a, b) => a[0] - b[0])
		.map(([, v]) => v)
		.join("");
}

/** The CAMOU_CONFIG these launch options carry. */
export function launchConfig(
	fromOptions: Record<string, any>,
): Record<string, any> {
	const blob = camouConfigBlob(fromOptions);
	return blob ? JSON.parse(blob) : {};
}

/** The OS of the identity these launch options claim, the host's when they
 * claim no user agent. */
export function launchOs(fromOptions: Record<string, any>): OsName {
	return OS_NAMES[getTargetOs(launchConfig(fromOptions))];
}

/**
 * The core count the browser must be pinned to for these launch options, or
 * null: the identity's navigator.hardwareConcurrency when this host can honour
 * it (see cpu_affinity), so a page measuring parallelism sees the reported
 * number.
 */
export function pinnedCoreCount(
	fromOptions: Record<string, any>,
): number | null {
	const blob = camouConfigBlob(fromOptions);
	if (!blob || !cpuAffinity.supported()) return null;
	let value: unknown;
	try {
		const parsed = JSON.parse(blob);
		value =
			parsed && typeof parsed === "object" && !Array.isArray(parsed)
				? parsed["navigator.hardwareConcurrency"]
				: undefined;
	} catch {
		return null;
	}
	// The host's count, not this process's live mask: a concurrent pinned
	// launch narrows that while its browser spawns.
	const cores = cpuAffinity.hostCoreCount();
	if (
		typeof value === "number" &&
		Number.isInteger(value) &&
		value >= 1 &&
		value < cores
	) {
		return value;
	}
	return null;
}

/**
 * Whether the CAMOU_CONFIG in a set of launch options spoofs any window
 * dimension. The config is chunked across CAMOU_CONFIG_<n> env vars, so
 * reassemble it in index order before looking.
 */
export function spoofsWindowDimensions(
	fromOptions: Record<string, any>,
): boolean {
	const blob = camouConfigBlob(fromOptions);
	if (!blob) return false;
	return WINDOW_DIM_KEYS.some((key) => blob.includes(key));
}

/** Fill STOCK_MEDIA_DEFAULTS into any media option the caller left unset. */
function withStockMediaDefaults(
	opts: Record<string, any>,
): Record<string, any> {
	const out = { ...opts };
	for (const [option, value] of Object.entries(STOCK_MEDIA_DEFAULTS)) {
		if (out[option] === undefined) out[option] = value;
	}
	return out;
}

/**
 * Default newPage()/newContext() to the host's own media features.
 *
 * Explicit colorScheme / reducedMotion / forcedColors / contrast from the caller
 * always wins; this only replaces Playwright's silent defaults.
 */
export function attachStockMediaDefaults<T>(target: T): T {
	for (const name of ["newPage", "newContext"] as const) {
		const original = (target as any)[name];
		if (typeof original !== "function") continue;
		(target as any)[name] = (options?: Record<string, any>, ...rest: any[]) =>
			original.call(target, withStockMediaDefaults(options ?? {}), ...rest);
	}
	return target;
}

const SOCKS5_AUTH = Symbol.for("camoucat.socks5Auth");

/**
 * Let newContext()/newPage() of `target` take a SOCKS5 proxy with a username
 * and password (python/camoucat/src/utils.py attach_socks5_auth).
 *
 * Playwright refuses one ("Browser does not support socks5 proxy
 * authentication"). The context is made with the proxy alone, and an init
 * script hands Juggler the credentials before newContext() resolves
 * (socks5Auth, proxyAuthInitScript). Playwright's newPage() makes its context
 * through newContext(), so it is covered too.
 */
export function attachSocks5Auth<T>(target: T): T {
	const owner = target as any;
	const original = owner?.newContext;
	if (typeof original !== "function" || original[SOCKS5_AUTH]) return target;
	const newContext = async (options?: Record<string, any>, ...rest: any[]) => {
		const [proxy, auth] = socks5Auth(options?.proxy);
		const context = await original.call(
			target,
			options && auth ? { ...options, proxy } : options,
			...rest,
		);
		if (auth) await context.addInitScript(proxyAuthInitScript(auth));
		return context;
	};
	(newContext as any)[SOCKS5_AUTH] = true;
	owner.newContext = newContext;
	return target;
}

/**
 * Warn when newPage()/newContext() asks for isMobile: Camoucat only has desktop
 * identities, and Juggler ignores the option (TargetRegistry.js).
 */
export function attachDesktopOnlyWarning<T>(target: T): T {
	for (const name of ["newPage", "newContext"] as const) {
		const original = (target as any)[name];
		if (typeof original !== "function") continue;
		(target as any)[name] = (options?: Record<string, any>, ...rest: any[]) => {
			if (options?.isMobile || options?.is_mobile)
				LeakWarning.warn(loadWarnings().is_mobile);
			return original.call(target, options, ...rest);
		};
	}
	return target;
}

/**
 * Warn when a browser launched without a proxy gets a context proxy: the
 * browser's own traffic (the push connection every context shares) then takes
 * the first proxied context's proxy for the browser's life
 * (TargetRegistry.getProxyInfo).
 */
export function attachSharedTrafficWarning<T>(target: T): T {
	for (const name of ["newPage", "newContext"] as const) {
		const original = (target as any)[name];
		if (typeof original !== "function") continue;
		(target as any)[name] = (options?: Record<string, any>, ...rest: any[]) => {
			if (options?.proxy)
				LeakWarning.warn(loadWarnings().context_proxy_without_launch_proxy);
			return original.call(target, options, ...rest);
		};
	}
	return target;
}

/**
 * Whether the canvas is covered, and whether the identity's GPU is native.
 *
 * The canvas and WebGL render on the host. An identity on the host's OS that
 * names no GPU claims none: the browser reports its own GPU and WebGL
 * parameters, which match its pixels by construction, and nothing is read or
 * written for them (native). Any other identity contradicts the pixels, so its
 * canvas is covered unless the caller chose canvas_noise: false; a GPU named
 * on the host's OS is not checked against the host's, so it is covered too.
 * canvas_noise: true covers every canvas and draws a GPU.
 */
export function planRendering(
	targetOs: string | null,
	canvasNoise: boolean | null | undefined,
	namedGpu: Gpu | null,
): [boolean, boolean] {
	if (canvasNoise) return [true, false];
	if (targetOs && targetOs === utilsDeps.hostOsKey() && namedGpu === null)
		return [false, true];
	return [canvasNoise == null, false];
}

/**
 * For a launch without the canvas placeholder, the OS its contexts must
 * claim: the host's, with the browser's own GPU (planRendering). Only for the
 * default `canvasNoise` (undefined); a caller who chose it, or built the
 * options, keeps their contexts as they ask.
 */
export function hostIdentity(
	fromOptions: Record<string, any>,
	canvasNoise: boolean | undefined,
): TargetOS | null {
	const prefs = fromOptions.firefoxUserPrefs ?? {};
	// A farm-rendered browser draws there, not on this host.
	const env = fromOptions.env ?? {};
	if (
		canvasNoise != null ||
		hasCanvasPlaceholder(prefs) ||
		pro.RENDER_FILE_ENV in env
	)
		return null;
	// Without the placeholder, the launch claimed the host's OS and no named GPU.
	return utilsDeps.hostOsKey();
}

/** This machine's OS as `os` names it; undefined where no browser runs. */
function hostOsName(): OsName | undefined {
	const key = utilsDeps.hostOsKey();
	return key ? OS_NAMES[key] : undefined;
}

/**
 * Record on `browser` the OS it launched as, and whether its contexts may claim
 * another: a Pro build, which runs on a lease, renders other OSes.
 */
export function markLaunchOs(
	browser: any,
	fromOptions: Record<string, any>,
	iKnowWhatImDoing: boolean | undefined,
): void {
	browser._camoucatLaunchOs = launchOs(fromOptions);
	browser._camoucatAnyOs =
		Boolean(iKnowWhatImDoing) || pro.LEASE_FILE_ENV in (fromOptions.env ?? {});
}

/**
 * The OS a new context on `browser` claims, and whether it keeps the browser's
 * own GPU (no GPU drawn or claimed for it).
 *
 * It is the launch's OS unless the caller names another, which a standard
 * browser refuses (UnsupportedOSSpoof) as a launch does.
 *
 * On a browser without the canvas placeholder they are the host's OS and GPU,
 * since the canvas renders there; asking for another OS, or a preset that
 * names a GPU, throws.
 */
export function contextIdentity(
	browser: any,
	os: string | undefined,
	preset: Record<string, any> | undefined,
	iKnowWhatImDoing?: boolean,
): [string | undefined, boolean] {
	const hostOs: TargetOS | null | undefined = browser._camoucatHostIdentity;
	const launchedAs: string | undefined = browser._camoucatLaunchOs;
	const ownOs = hostOs ? OS_NAMES[hostOs] : hostOsName();
	const presetPlatform = preset?.navigator?.platform;
	const asked = [
		os,
		presetPlatform ? targetOsFromPlatform(presetPlatform) : undefined,
	].filter((name): name is string => Boolean(name) && name !== launchedAs);
	if (launchedAs && !(iKnowWhatImDoing || browser._camoucatAnyOs))
		refuseOtherOs(asked, ownOs, warningText);
	if (!hostOs) return [os || launchedAs || ownOs, false];
	const hostName = OS_NAMES[hostOs];
	const hasPreset = pyTruthy(preset);
	const presetGpu = preset?.webgl ?? {};
	if (
		(os || hostName) !== hostName ||
		(hasPreset &&
			targetOsFromPlatform(preset?.navigator?.platform ?? "") !== hostName) ||
		pyTruthy(presetGpu.unmaskedVendor) ||
		pyTruthy(presetGpu.unmaskedRenderer)
	) {
		throw new ValueError(
			`This browser renders its canvas as this ${hostName} machine, so its contexts claim it and ` +
				"its own GPU. Launch it with canvas_noise: true to give a context another OS or a GPU.",
		);
	}
	return [hostName, true];
}

/**
 * Normalise a context-options object onto the JS API's `viewport: null`,
 * defaulting to it when the caller expressed no preference. Playwright-Python
 * takes `no_viewport=True`; a caller-supplied `noViewport` is accepted and
 * translated.
 */
export function applyNoViewport(
	opts: Record<string, any>,
): Record<string, any> {
	const out = { ...opts };
	if ("noViewport" in out) {
		const noViewport = out.noViewport;
		delete out.noViewport;
		if (noViewport && !("viewport" in out)) out.viewport = null;
		return out;
	}
	if (!("viewport" in out)) out.viewport = null;
	return out;
}

/**
 * Default newPage()/newContext() to no viewport.
 *
 * Playwright applies a 1280x720 viewport by default, which makes Juggler ask
 * the content window to become 1280x720 (TargetRegistry.updateViewportSize).
 * When Camoucat is pinning the window to a spoofed size, that request can
 * never be satisfied, and awaitViewportDimensions has no timeout -- so the
 * second newPage() hangs forever (daijro/camoucat#666). An explicit viewport
 * from the caller always wins.
 */
export function attachNoViewportDefault<T>(target: T): T {
	for (const name of ["newPage", "newContext"] as const) {
		const original = (target as any)[name];
		if (typeof original !== "function") continue;
		(target as any)[name] = (options?: Record<string, any>, ...rest: any[]) =>
			original.call(target, applyNoViewport(options ?? {}), ...rest);
	}
	return target;
}

/**
 * Start the display headless="virtual" or "virtual-gpu" asks for.
 *
 * Takes the display's own options out of `options` and points the launch at
 * the display. Returns the display, or null, and the headless value to launch
 * with.
 */
/**
 * The render node a headless launch draws with (headlessRenderNode); the
 * browser's glxtest and GfxInfo read it. Empty: Mesa's software rasterizer.
 */
export const HEADLESS_RENDER_NODE_ENV = "CAMOU_HEADLESS_RENDER_NODE";

/**
 * The pref a build with native headless rendering sets in its .cfg, which is named
 * after the product or, in a build from before the rename, its alias.
 */
const NATIVE_HEADLESS_PREF = "layers.gpu-process.allow-headless";

/** Whether the build at `executablePath` draws headless on a GPU; an older one draws in software. */
function drawsHeadlessOnGpu(executablePath: string): boolean {
	for (const name of PRODUCT.names) {
		let cfg: string;
		try {
			cfg = fs.readFileSync(buildFile(executablePath, `${name}.cfg`), "utf-8");
		} catch {
			continue;
		}
		return cfg.includes(`defaultPref("${NATIVE_HEADLESS_PREF}", true)`);
	}
	return false;
}

/**
 * Have a headless=true launch on Linux draw on a GPU, as a window does: the one
 * already named in `env`, else CAMOUCAT_GPU's or the host's only or boot GPU.
 *
 * The display goes: 159.0-beta.49 ignores the named GPU when it has one, and
 * headless Firefox needs none. It stays where there is no GPU, and for an older
 * build, whose headless WebGL is the display's.
 */
function drawHeadlessOnGpu(env: EnvVars, executablePath: string): void {
	if (
		(env.DISPLAY || env.WAYLAND_DISPLAY) &&
		!drawsHeadlessOnGpu(executablePath)
	) {
		if (env[HEADLESS_RENDER_NODE_ENV] != null) {
			throw new ValueError(
				"gpu: this browser build draws headless=True on the display, not on a GPU you name. " +
					"Run `camoucat fetch` for a newer build, or unset DISPLAY and WAYLAND_DISPLAY.",
			);
		}
		return;
	}
	if (env[HEADLESS_RENDER_NODE_ENV] == null) {
		const node = utilsDeps.headlessRenderNode(undefined);
		if (node === null) return;
		env[HEADLESS_RENDER_NODE_ENV] = node;
	}
	delete env.DISPLAY;
	delete env.WAYLAND_DISPLAY;
}

/**
 * Point a headless="virtual" or "virtual-gpu" launch to headless=true.
 *
 * `display` is the one startVirtualDisplay() started, so a caller's own X
 * display (virtual_display) never warns. Nor does a build whose headless mode
 * can still be told from a window: there the display is the better choice.
 */
export function warnIfVirtualDisplayDeprecated(
	display: VirtualDisplay | null,
	executablePath: string | undefined,
): void {
	if (!display || !executablePath) return;
	if (drawsHeadlessOnGpu(executablePath)) {
		warn(loadWarnings().virtual_display_deprecated, "FutureWarning");
	}
}

export async function startVirtualDisplay(
	headless: Headless | undefined,
	debug: boolean | undefined,
	options: LaunchOptions & GpuDisplayOptions,
): Promise<[VirtualDisplay | null, boolean | undefined]> {
	const { gpu, require_gpu } = options;
	delete options.gpu;
	delete options.require_gpu;
	const env = options.env ?? process.env;
	if (headless === true && utilsDeps.hostOsKey() === "lin") {
		if (require_gpu !== undefined) {
			throw new ValueError(
				"require_gpu applies to headless='virtual-gpu' only",
			);
		}
		if (gpu !== undefined) {
			// "software" is an empty name: unset, launchOptions picks a card.
			const node = utilsDeps.headlessRenderNode(gpu) ?? "";
			options.env = { ...env, [HEADLESS_RENDER_NODE_ENV]: node };
		}
		return [null, headless];
	}
	let display: VirtualDisplay;
	if (headless === "virtual-gpu") {
		display = new GpuDisplay(
			utilsDeps.selectGpu(gpu),
			debug ?? false,
			require_gpu !== false,
		);
		options.firefox_user_prefs = {
			...GPU_PREFS,
			...options.firefox_user_prefs,
		};
	} else if (gpu !== undefined || require_gpu !== undefined) {
		throw new ValueError(
			"gpu applies to headless='virtual-gpu' and headless=true on Linux; " +
				"require_gpu to headless='virtual-gpu' only",
		);
	} else if (headless === "virtual") {
		// A host profile presents the display's own size, so its display is a
		// common monitor rather than the 1x1 root an injected screen hides. Only
		// the lease says whether a profile is one, and it is minted after this
		// display starts, so every profile gets that monitor: a drawn one injects
		// its own screen over it.
		// So does a passthrough browser's.
		const presentsDisplay =
			Boolean(options.passthrough) || options.profile != null;
		const screen =
			presentsDisplay && !PRODUCT.getenv(SCREEN_KEY)
				? PASSTHROUGH_SCREEN
				: undefined;
		display = new VirtualDisplay(PRODUCT, debug ?? false, screen);
	} else {
		return [null, headless];
	}
	options.virtual_display = await display.get();
	if (Array.isArray(display.size))
		DISPLAY_SIZES.set(options.virtual_display as string, display.size);
	// Set for every display: a number is reused once its server is gone.
	DISPLAY_GPUS.set(
		options.virtual_display as string,
		display instanceof GpuDisplay ? display.gpu.pciAddress : SOFTWARE,
	);
	return [display, false];
}

/**
 * The Firefox version of the build about to launch: the named executable's own
 * application.ini, or the installed release. A named executable without one
 * throws, since claiming another build's version would leak in the UA.
 */
export function resolveVerstr(executablePath?: string | null): string {
	if (!executablePath) return utilsDeps.installedVerStr();
	const ini = buildFile(executablePath, "application.ini");
	for (const line of fs.readFileSync(ini, "utf-8").split(/\r\n|\r|\n/)) {
		if (line.startsWith("Version=")) {
			return line.slice("Version=".length).trim();
		}
	}
	throw new ValueError(`${ini} names no Version`);
}

/** A bound on the screen a generated fingerprint may claim. */
type ScreenConstraint =
	| Screen
	| {
			min_width?: number;
			max_width?: number;
			min_height?: number;
			max_height?: number;
			minWidth?: number;
			maxWidth?: number;
			minHeight?: number;
			maxHeight?: number;
	  };

function toScreen(screen: ScreenConstraint): Screen {
	if (screen instanceof Screen) return screen;
	const s = screen as Record<string, number | undefined>;
	return new Screen({
		minWidth: s.minWidth ?? s.min_width,
		maxWidth: s.maxWidth ?? s.max_width,
		minHeight: s.minHeight ?? s.min_height,
		maxHeight: s.maxHeight ?? s.max_height,
	});
}

export interface LaunchOptions {
	/** Camoucat properties to use.
	 * (read https://github.com/daijro/camoucat/blob/main/README.md) */
	config?: Record<string, any>;
	/** Operating system to use for the fingerprint generation. Can be
	 * "windows", "macos", "linux", or a list to randomly choose from.
	 * Default: this machine's own OS; a Pro build on Linux also draws Windows.
	 * Another OS needs Camoucat Pro, which renders it. A standard build throws
	 * UnsupportedOSSpoof unless `i_know_what_im_doing: true`, and takes this
	 * machine's OS from a list that names it. */
	os?: ListOrString;
	/** Whether to block all images. */
	block_images?: boolean;
	/** Whether to block WebRTC entirely. */
	block_webrtc?: boolean;
	/** Whether to block WebGL. To prevent leaks, only use this for special cases. */
	block_webgl?: boolean;
	/** Disables the Cross-Origin-Opener-Policy, allowing elements in cross-origin
	 * iframes, such as the Turnstile checkbox, to be clicked. */
	disable_coop?: boolean;
	/** Use a specific WebGL vendor/renderer pair, as [vendor, renderer]. */
	webgl_config?: [string, string];
	/** The CPU the identity computes as: { arch: "x86" or "arm", manufacturer },
	 * either key optional (a manufacturer implies its arch). Firefox never
	 * reports it, but canvas pixels, Web Audio samples, encoded Opus,
	 * relaxed-SIMD wasm and NaN signs differ between x86-64 and ARM64, and
	 * canvas and Opus between Intel and AMD; the browser computes them as the
	 * claimed CPU does. Manufacturers per OS: macos x86 intel, arm apple;
	 * windows x86 intel or amd, arm qualcomm; linux x86 intel or amd, arm
	 * apple, qualcomm, broadcom, nvidia, ampere, rockchip, mediatek, amlogic or
	 * allwinner. A pair no machine on the OS has (an AMD Mac, an Apple x86 CPU),
	 * or one the GPU contradicts (an Apple GPU on x86, an Intel iGPU on AMD),
	 * throws ValueError. Without `os`, the OS is drawn among those with a
	 * recorded GPU for the CPU. By default the CPU follows the GPU (Apple GPU:
	 * Apple ARM; Intel iGPU or Intel Mac: Intel; Radeon iGPU: AMD) and a core
	 * count only Intel ships, otherwise x86 drawn 81% Intel, as among
	 * Firefox's x86 users. */
	cpu?: { arch?: "x86" | "arm"; manufacturer?: string };
	/** Calculate longitude, latitude, timezone, country, & locale based on the IP
	 * address. Pass the target IP address to use, or `true` to find it. */
	geoip?: string | boolean;
	/** Name of the GeoIP database to use (e.g. "GeoIP AIO by daijro"). */
	geoip_db?: string;
	/** Driver-side humanization per channel, `{ mouse, keyboard, scroll, seed }` of myuri() or raw(); `true` is myuri() on every channel, and a channel the object omits is myuri(). The browser never humanizes input itself. */
	humanize?: HumanizeSetting;
	/** Locale(s) to use. The first listed locale is used for the Intl API. */
	locale?: string | string[];
	/** List of Firefox addons to use (paths to extracted addons). */
	addons?: string[];
	/** Fonts to load into Camoucat (in addition to the target `os`'s). */
	fonts?: string[];
	/** If enabled, OS-specific system fonts will not be passed to Camoucat. */
	custom_fonts_only?: boolean;
	/** Default addons to exclude. */
	exclude_addons?: DefaultAddon[];
	/** Constrains the screen dimensions of the generated fingerprint. */
	screen?: ScreenConstraint;
	/** Set a fixed window size instead of generating a random one. */
	window?: [number, number];
	/** Use a custom fpgen fingerprint. */
	fingerprint?: Record<string, any>;
	/** Opt into real fingerprint presets: `true` for a random bundled preset,
	 * or a preset object. */
	fingerprint_preset?: boolean | Record<string, any>;
	/** Firefox version to use. Defaults to the current Camoucat version. */
	ff_version?: number;
	/** Whether to run the browser in headless mode. Defaults to false.
	 * `true` is Firefox's own headless mode and starts no display; only
	 * `"virtual"` and `"virtual-gpu"` (Camoucat, NewBrowser and launchServer)
	 * start one. launchOptions() alone starts no display. */
	headless?: boolean;
	/** Whether to enable running scripts in the main world ("mw:" prefix). */
	main_world_eval?: boolean;
	/** Whether to allow addons to open new tabs. Defaults to false. */
	allow_addon_new_tab?: boolean;
	/** Custom Camoucat browser executable path. */
	executable_path?: string;
	/** Select a specific installed browser version ("official/beta.20",
	 * "beta.20", "134.0.2-beta.20"). Never downloaded. Defaults to the paired build. */
	browser?: string;
	/** Firefox user preferences to set. */
	firefox_user_prefs?: Record<string, any>;
	/** Proxy to use for the browser. */
	proxy?: ProxyConfig;
	/**
	 * Who resolves names behind a SOCKS5 proxy: "exit" (default), the proxy;
	 * "doh", the browser, by DoH through the proxy. Both use HTTP/3 where the
	 * proxy grants UDP ASSOCIATE, in a Camoucat newer than 159.0-beta.52. See
	 * docs/proxy-dns.md in the browser's repository.
	 */
	proxy_dns?: "doh" | "exit";
	/** Cache previous pages, requests, etc (uses more memory). */
	enable_cache?: boolean;
	/** Arguments to pass to the browser. */
	args?: string[];
	/** Environment variables to set. Defaults to a copy of process.env. */
	env?: EnvVars;
	/** Suppress leak warnings for options you are deliberately overriding. */
	i_know_what_im_doing?: boolean;
	/** Prints the config being sent to Camoucat. */
	debug?: boolean;
	/** Virtual display number, e.g. ":99". Handled by Camoucat, NewBrowser and launchServer. */
	virtual_display?: string;
	/** Pin the browser to navigator.hardwareConcurrency cores (Linux/Windows).
	 * OFF by default -- it costs real CPU and serializes concurrent launches. */
	pin_cpu_cores?: boolean;
	/** Replace canvas and WebGL readback with random data, as
	 * privacy.resistFingerprinting does in LibreWolf, Tor Browser and Mullvad
	 * Browser. Stock Firefox does not, so it warns. By default (undefined) an
	 * identity on the host's OS that names no GPU claims none and keeps the
	 * browser's own GPU and canvas, uncovered (native); it is on whenever the
	 * identity claims another OS or names a GPU (webgl_config, a preset's, or
	 * webGl:* config keys), whose canvas would otherwise show the host. */
	canvas_noise?: boolean | null;
	/** The display's ICC colour profile, which ICC-tagged images are converted
	 * to (a page reads it from their decoded pixels): ICC bytes or a path, e.g.
	 * one recorded with GetICMProfileW on a real machine. Default (undefined or
	 * false): the browser's own, the host display's as stock Firefox uses. */
	display_profile?: DisplayProfileOption;
	/** Draw an identity of a machine that has a webcam, for pages that need one
	 * and for camera(page). Default (undefined or false): some have one and some
	 * have none, as real machines do. Grants nothing: a page still has to be
	 * allowed it. */
	camera?: boolean;
	/** Camoucat Pro key (cfp_live_...). Defaults to CAMOUCAT_PRO_KEY, then the
	 * key `camoucat login` stored. A Pro build is launched with a lease minted
	 * with it (see the README's "Camoucat Pro"); the lease is released when the
	 * browser closes, or at exit when these options are launched without
	 * NewBrowser/Camoucat. */
	pro_key?: string;
	/** A Camoucat Pro profile's key (any name up to 64 characters). The browser
	 * presents the profile's identity, the same on every launch, and its state
	 * (cookies, storage, logins) is restored before the launch and synced back
	 * when it closes. Needs `os`; the launch is a persistent context. */
	profile?: string;
	/** The warm plan a new `profile` is created with: `"none"` (the default
	 * with your own `proxy`) is the only plan whose state syncs to this
	 * machine; `"standard"` and `"continuous"` profiles are kept warm in the
	 * cloud and launch with their identity only. Left out, the API decides. */
	warm_plan?: "none" | "standard" | "continuous";
	/** A managed proxy, paid from the account's wallet: a `Managed` naming the
	 * provider, type, network and country wanted, `true` for the defaults, or
	 * `false` for none. Any build takes it with a Camoucat Pro key. Left out, a
	 * `profile` gets the default and a launch without one goes direct. With
	 * your own `proxy` there is none, and passing both throws. */
	managed?: boolean | Managed;
	/** Camoucat Pro: where WebGL, WebGPU and canvas are drawn. `false` draws
	 * them on this machine's GPU and sets the Pro build's
	 * camoufox.pro.render_local pref; it needs no key, and a standard build,
	 * which always renders here, takes it. `true` draws them on the Pro render
	 * farm's GPU, and throws on a Mac. Left out, a Windows identity launched
	 * from Linux uses the farm, and every other launch renders here.
	 * `headless: "virtual-gpu"` sets `false`. */
	farm_gpu?: boolean;
	/** Camoucat Pro's own pool warmer only: the pool profile ('prf_<uuid>') this
	 * launch presents, so its lease draws on the GPU that profile is pinned to.
	 * Any other account's mint is refused. */
	pool_profile?: string;
	/** The hardware half of a new Camoucat Pro `profile`: `"drawn"` (the
	 * default) draws a whole identity, and `"host"` makes a host profile, whose
	 * hardware is the machine it launches on. Pro draws and keeps its fonts and
	 * voices, and syncs its state; the browser presents this machine's own
	 * platform, user agent, cores, screen, GPU and media devices, never
	 * rendered on the farm. Later launches need not pass it: the profile says
	 * what it is. screen, webgl_config, cpu or `canvas_noise: true` draw that hardware
	 * again, as a standard launch does, with a warning: the profile then no
	 * longer presents its machine. */
	hardware?: "drawn" | "host";
	/** Launch the browser as this machine's own: no identity is drawn or sent, so
	 * pages read this machine's user agent, screen, GPU, fonts, timezone and
	 * languages. Behaviour options (proxy, headless, addons, humanize, block_*)
	 * still apply; an option that sets an identity throws ValueError. A Camoucat
	 * Pro build takes a lease for this machine's own OS, rendered here. */
	passthrough?: boolean;
	/** Additional Firefox launch options, passed straight through to Playwright. */
	[key: string]: any;
}

/**
 * Where a Pro lease's identity renders. An identity Pro does not support on
 * this machine (pro.identitySupported) launches all the same, with a warning,
 * rendered here as a standard build renders it. A supported one renders on the
 * farm with `farm_gpu: true`, or with farm_gpu unset when pro.farmByDefault (a
 * Windows identity from Linux); otherwise here. Here means the lease asks for
 * no farm GPU and the build's render_local pref is set (a caller's own value
 * of the pref wins).
 */
function chooseRendering(
	targetOs: string,
	farmGpu: boolean | undefined,
	proRequest: pro.LeaseRequest,
	firefoxUserPrefs: Record<string, unknown>,
	iKnowWhatImDoing: boolean | undefined,
): void {
	const supported = pro.warnIdentityOs(targetOs, undefined, iKnowWhatImDoing);
	const farm =
		supported &&
		(farmGpu === true || (farmGpu == null && pro.farmByDefault(targetOs)));
	if (farm) return;
	proRequest.gpu = false;
	if (!(pro.RENDER_LOCAL_PREF in firefoxUserPrefs))
		firefoxUserPrefs[pro.RENDER_LOCAL_PREF] = true;
}

/**
 * Builds the Playwright Firefox launch options for Camoucat.
 *
 * Accepts all Playwright Firefox launch options, along with the Camoucat ones
 * documented on {@link LaunchOptions}.
 *
 * Camoucat Pro has not opened yet: without a Camoucat Pro key (pro_key,
 * CAMOUCAT_PRO_KEY or `camoucat login`), profile, warm_plan, managed,
 * farm_gpu, pool_profile and hardware, and a Pro build, throw ProNotLaunched, before
 * anything is downloaded (`managed: false` and `farm_gpu: false` ask for
 * nothing: every launch can draw on this machine's GPU). Pro supports an
 * identity of this machine's OS, or Windows from Linux or Windows; any other
 * launches too, with a warning, rendered on this machine. A Mac never renders
 * remotely.
 */
export async function launchOptions(
	options: LaunchOptions = {},
): Promise<Record<string, any>> {
	// A Pro lease or proxy session opened along the way goes back if the build fails.
	const held: Held = { lease: null, proxy: null };
	try {
		// buildLaunchOptions names its Firefox (setFirefoxMajor) for every GPU it draws or checks.
		return await coherence.withFirefoxRelease(null, () =>
			buildLaunchOptions(options, held),
		);
	} catch (error) {
		await held.lease?.release("error");
		await held.proxy?.release("error");
		throw error;
	}
}

/** What a launch opened along the way: a Pro lease, a managed proxy session. */
interface Held {
	lease: pro.Lease | null;
	proxy: ProxySession | null;
}

const OS_CODE: Record<string, "win" | "mac" | "lin"> = {
	windows: "win",
	macos: "mac",
	linux: "lin",
};

/** A profile's virtual display: a common monitor, since a host profile's browser presents its own screen. */
export const PROFILE_SCREEN = "1920x1080x24";
/** A passthrough launch's virtual display, for the same reason: the browser reports the display's own size. */
export const PASSTHROUGH_SCREEN = PROFILE_SCREEN;

/** The size of each virtual display startVirtualDisplay started, by its DISPLAY. */
export const DISPLAY_SIZES = new Map<string, [number, number]>();
/** And the PCI address of the card each draws on, or SOFTWARE for Xvfb, which has none. */
const DISPLAY_GPUS = new Map<string, string>();

/**
 * What a browser launched with these options draws on: the PCI address of the
 * card `headless: "virtual-gpu"` or a headless launch on Linux was
 * handed, or SOFTWARE when no GPU draws. null when the launch doesn't say: a
 * display it did not start, and macOS and Windows.
 */
function renderingGpu(
	headless: unknown,
	virtualDisplay: string | undefined,
	env: Record<string, unknown>,
	executablePath: string,
): string | null {
	if (virtualDisplay) return DISPLAY_GPUS.get(virtualDisplay) ?? null;
	// With a display left (drawHeadlessOnGpu), headless Firefox uses that display's GL.
	if (
		!headless ||
		utilsDeps.hostOsKey() !== "lin" ||
		env.DISPLAY ||
		env.WAYLAND_DISPLAY
	)
		return null;
	const node = env[HEADLESS_RENDER_NODE_ENV];
	if (!node || !drawsHeadlessOnGpu(executablePath)) return SOFTWARE;
	return (
		utilsDeps.enumerateGpus().find((gpu) => gpu.renderNode === node)
			?.pciAddress ?? null
	);
}

/**
 * The screen a browser launched with these options presents when nothing is
 * drawn for it, as [width, height, scale]: the virtual display's, else
 * Firefox's headless screen, else this machine's primary display.
 */
export function presentedScreen(
	headless: unknown,
	virtualDisplay: string | undefined,
	env: Record<string, unknown>,
): number[] {
	const size = virtualDisplay ? DISPLAY_SIZES.get(virtualDisplay) : undefined;
	if (size) return [...size, 1];
	if (headless) {
		const width = Number.parseInt(String(env.MOZ_HEADLESS_WIDTH ?? ""), 10);
		const height = Number.parseInt(String(env.MOZ_HEADLESS_HEIGHT ?? ""), 10);
		return [
			width > 0 ? width : HEADLESS_SCREEN[0],
			height > 0 ? height : HEADLESS_SCREEN[1],
			1,
		];
	}
	return utilsDeps.primaryDisplay() ?? [...HEADLESS_SCREEN, 1];
}

/** The options among these that name hardware, which a host profile otherwise takes from its machine. */
export function hostOverrides(options: Record<string, unknown>): string[] {
	return Object.entries(options)
		.filter(([name, value]) =>
			name === "canvas_noise" ? value === true : value != null,
		)
		.map(([name]) => name);
}

/** The Firefox version of the build at `executablePath`, without the build's release suffix. */
function firefoxVersion(executablePath: string): string {
	return resolveVerstr(executablePath).split("-", 1)[0];
}

/**
 * launchOptions() for `passthrough: true`: the behaviour options, and no
 * identity. The browser gets a config of switches only (addons, main world,
 * addon tabs) and the host's own fontconfig, so every value a page reads is
 * this machine's. Twin of Python's _passthrough_options.
 */
async function passthroughOptions({
	resolvedExecutable,
	executable_path,
	proxyWire,
	pro_key,
	proxy,
	proxy_dns,
	addons,
	exclude_addons,
	config,
	firefox_user_prefs,
	env,
	proEnv,
	args,
	headless,
	humanize,
	main_world_eval,
	allow_addon_new_tab,
	block_images,
	block_webrtc,
	block_webgl,
	disable_coop,
	enable_cache,
	i_know_what_im_doing,
	debug,
	passthrough,
	held,
}: {
	resolvedExecutable: string;
	executable_path: string | undefined;
	proxyWire: Managed | boolean | undefined;
	pro_key: string | undefined;
	proxy: LaunchOptions["proxy"];
	proxy_dns: LaunchOptions["proxy_dns"];
	addons: string[];
	exclude_addons: LaunchOptions["exclude_addons"];
	config: Record<string, any>;
	firefox_user_prefs: Record<string, any>;
	env: EnvVars;
	proEnv: EnvVars;
	args: string[];
	headless: LaunchOptions["headless"];
	humanize: LaunchOptions["humanize"];
	main_world_eval: boolean | undefined;
	allow_addon_new_tab: boolean | undefined;
	block_images: boolean | undefined;
	block_webrtc: boolean | undefined;
	block_webgl: boolean | undefined;
	disable_coop: boolean | undefined;
	enable_cache: boolean | undefined;
	i_know_what_im_doing: boolean;
	debug: boolean | undefined;
	passthrough: Record<string, any>;
	held: Held;
}): Promise<Record<string, any>> {
	if (proxyWire !== undefined) {
		held.proxy ??= await ProxySession.open(proxyWire, pro_key);
		proxy = held.proxy.proxy();
	}
	warnPassthrough(PRODUCT, proxy, i_know_what_im_doing);
	if (proxy && proxyCarriesNoUdp(String(proxy.server ?? ""))) {
		LeakWarning.warn(loadWarnings().proxy_http_no_udp, i_know_what_im_doing);
	}
	await applyProxyDns(proxy_dns, proxy, config, firefox_user_prefs, false);

	await utilsDeps.addDefaultAddons(addons, exclude_addons, resolvedExecutable);
	if (addons.length) {
		utilsDeps.confirmPaths(addons);
		config.addons = addons;
	}
	normalize(humanize);
	if (main_world_eval) setInto(config, "allowMainWorld", true);
	if (allow_addon_new_tab) setInto(config, "allowAddonNewtab", true);

	if (block_images) {
		LeakWarning.warn(loadWarnings().block_images, i_know_what_im_doing);
	}
	if (disable_coop) {
		LeakWarning.warn(loadWarnings().disable_coop, i_know_what_im_doing);
	}
	const profileDir = (passthrough.user_data_dir ?? passthrough.userDataDir) as
		| string
		| undefined;
	for (const [on, pref, stock, toggled] of [
		[block_images, "permissions.default.image", 1, 2],
		[block_webrtc, "media.peerconnection.enabled", true, false],
		[
			disable_coop,
			"browser.tabs.remote.useCrossOriginOpenerPolicy",
			true,
			false,
		],
	] as [unknown, string, unknown, unknown][]) {
		setTogglePref(
			firefox_user_prefs,
			pref,
			Boolean(on),
			stock,
			toggled,
			profileDir,
		);
	}
	// A persistent context takes its context options here.
	if (passthrough.is_mobile || passthrough.isMobile) {
		LeakWarning.warn(loadWarnings().is_mobile, i_know_what_im_doing);
	}
	if (block_webgl) {
		firefox_user_prefs["webgl.disabled"] = true;
		LeakWarning.warn(loadWarnings().block_webgl, i_know_what_im_doing);
	}
	if (enable_cache) {
		mergeInto(firefox_user_prefs, CACHE_PREFS);
	}
	if (debug) {
		console.log("[DEBUG] Config:");
		console.log(inspect(config, { depth: null, sorted: true }));
	}

	warnIfExecutablePredatesPlaywright(executable_path);
	utilsDeps.validateConfig(config, executable_path);

	const [launchProxy, proxyAuth] = socks5Auth(proxy);
	const envVars: EnvVars = {
		...utilsDeps.getEnvVars(config, utilsDeps.osName(), executable_path, false),
		...getPrefEnvVars(firefox_user_prefs),
		...(proxyAuth ? proxyAuthEnv(proxyAuth) : {}),
		...env,
	};
	Object.assign(envVars, proEnv);
	const result: Record<string, any> = {
		executablePath: resolvedExecutable,
		args,
		env: envVars,
		firefoxUserPrefs: firefox_user_prefs,
		headless,
		...passthrough,
	};
	if (launchProxy != null) result.proxy = launchProxy;
	return result;
}

async function buildLaunchOptions(
	{
		config,
		os: targetOsOption,
		block_images,
		block_webrtc,
		block_webgl,
		disable_coop,
		webgl_config,
		cpu,
		geoip,
		geoip_db,
		humanize,
		locale,
		addons,
		fonts,
		custom_fonts_only,
		exclude_addons,
		screen,
		window,
		fingerprint,
		fingerprint_preset,
		ff_version,
		headless,
		main_world_eval,
		allow_addon_new_tab,
		executable_path,
		browser,
		firefox_user_prefs,
		proxy,
		proxy_dns,
		enable_cache,
		args,
		env,
		i_know_what_im_doing,
		debug,
		virtual_display,
		pin_cpu_cores,
		canvas_noise,
		display_profile,
		camera,
		pro_key,
		profile,
		warm_plan,
		managed,
		farm_gpu,
		pool_profile,
		hardware,
		passthrough: hostFingerprint,
		...passthrough
	}: LaunchOptions,
	held: Held,
): Promise<Record<string, any>> {
	if (hostFingerprint) {
		// Before anything else, a Pro key check included: the caller asked for two launches at once.
		try {
			checkPassthrough(PRODUCT, {
				config,
				os: targetOsOption,
				fingerprint,
				fingerprint_preset,
				webgl_config,
				cpu,
				screen,
				window,
				fonts,
				custom_fonts_only,
				locale,
				geoip,
				canvas_noise,
				pin_cpu_cores,
				ff_version,
			});
		} catch (error) {
			throw new ValueError((error as Error).message);
		}
		if (display_profile != null && display_profile !== false) {
			throw new ValueError(
				"passthrough=True keeps the display's own colour profile: pass no display_profile.",
			);
		}
		if (camera) {
			throw new ValueError(
				"passthrough=True keeps this machine's own cameras: pass no camera.",
			);
		}
		if (profile != null || pool_profile != null) {
			throw new ValueError(
				"passthrough=True presents this machine, and a profile presents its own identity: " +
					"pass one of them.",
			);
		}
		if (farm_gpu === true) {
			throw new ValueError(
				"passthrough=True renders on this machine's own GPU, so it takes no farm_gpu: true.",
			);
		}
	}
	// Before anything is downloaded, written or leased.
	pro.checkProOptions(
		{ profile, warm_plan, managed, farm_gpu, pool_profile, hardware },
		pro_key,
	);
	pro.checkFarmGpu(farm_gpu);
	// The launch fills these in, so it works on copies: a caller's object
	// reused for a second launch would otherwise carry the first identity's
	// values in, as if the caller had set them.
	config = { ...config };
	addons = [...(addons ?? [])];
	args = [...(args ?? [])];
	firefox_user_prefs = { ...firefox_user_prefs };

	// Set default values for optional arguments
	headless ??= false;
	// The caller's own prefs, before the launcher adds any: a display profile
	// never replaces one of these.
	const userPrefKeys = new Set(Object.keys(firefox_user_prefs));
	custom_fonts_only ??= false;
	i_know_what_im_doing ??= false;
	// Keep per-launch overrides isolated from the process environment and from
	// mappings supplied by callers. In particular, DISPLAY must not outlive the
	// virtual display that owns it.
	env = env == null ? ({ ...process.env } as EnvVars) : { ...env };
	// CAMOUCAT_EXECUTABLE_PATH points every launch at a specific build without
	// threading the path through each call site; the CI runners set it.
	const envExecutable = (PRODUCT.getenv("EXECUTABLE_PATH") ?? "").trim();
	if (browser) {
		if (executable_path || envExecutable) {
			throw new ValueError(
				`browser '${browser}' selects an installed build, but ` +
					`${executable_path ? "executable_path" : PRODUCT.envVar("EXECUTABLE_PATH")} ` +
					"names a binary too. Pass one of them.",
			);
		}
		// A selected build is launched like a caller's own binary: its files
		// are read from beside it, and the paired build is neither used nor fetched.
		executable_path = utilsDeps.selectedLaunchPath(browser);
	} else if (executable_path == null && envExecutable) {
		executable_path = envExecutable;
	}
	if (typeof executable_path === "string") {
		executable_path = path.resolve(executable_path);
	}

	// The managed install is resolved lazily in Python (camoucat_path() may
	// download); here that download is async, so do it before any sync lookup.
	if (!executable_path) {
		await utilsDeps.ensureCamoucatInstalled();
	}

	// The binary that will launch, whose files the launch reads.
	const resolvedExecutable = executable_path
		? String(executable_path)
		: utilsDeps.launchPath();
	// Before anything else reads the build: the directory it probes is named after it.
	utilsDeps.ensureBrowserProfileDir(env, resolvedExecutable);
	// Here and not only in NewBrowser, so a caller that launches with these
	// options itself (Playwright's launch(), a Pro lease) gets the same GPU.
	if (headless === true && utilsDeps.hostOsKey() === "lin") {
		drawHeadlessOnGpu(env, resolvedExecutable);
	}
	// Juggler focuses the window before each action, and on macOS Gecko takes the
	// focus from the user's app for it, at every page and click (daijro/camoucat#739).
	// The page stays focused without it (tribal rule driven-pages-stay-focused).
	if (!headless && utilsDeps.hostOsKey() === "mac") {
		setInto(firefox_user_prefs, "mozilla.widget.raise-on-setfocus", false);
	}

	// A Pro build does not start without a lease. The caller's own lease file,
	// if they hold one, wins, as every other variable in the environment does.
	const proBuild = pro.readBuild(
		buildFile(resolvedExecutable, "pro-build.json"),
	);
	const leased = Boolean(proBuild) && !(pro.LEASE_FILE_ENV in env);
	// A caller who brings their own lease file already holds one; any other
	// launch of a Pro build mints one, with a key.
	if (leased) {
		pro.requireKey(
			`The ${PRODUCT.title} Pro build at ${resolvedExecutable}`,
			pro_key,
		);
	}
	const proRequest: pro.LeaseRequest = {};
	if (profile != null) proRequest.profile = profile;
	if (warm_plan != null) {
		if (profile == null) {
			throw new ValueError("warm_plan applies to a profile: pass profile too.");
		}
		proRequest.warm_plan = warm_plan;
	}
	if (hardware != null) {
		if (profile == null) {
			throw new ValueError("hardware applies to a profile: pass profile too.");
		}
		if (hardware !== "drawn" && hardware !== "host") {
			throw new ValueError(
				`hardware is 'drawn' or 'host', not ${JSON.stringify(hardware)}.`,
			);
		}
		proRequest.hardware = hardware;
	}
	const wire = managedRequest(managed, { profile, proxy });
	// A Pro build's managed proxy is a section of its lease, and your own proxy tells the lease to
	// add none. A standard build has no lease: it opens a proxy session of its own, below, and only
	// when the launch asked for one, so nobody is put on a metered proxy they did not choose.
	let proxyWire: Managed | boolean | undefined;
	if (!proBuild) {
		if (wire !== undefined && wire !== false) proxyWire = wire;
	} else if (wire !== undefined && (leased || managed !== undefined)) {
		proRequest.managed = wire;
	}
	if (pool_profile != null) {
		if (profile != null) {
			throw new ValueError(
				"pool_profile and profile conflict: a warm launch presents a pool profile.",
			);
		}
		proRequest.pool_profile = pool_profile;
	}
	if (farm_gpu === true && !leased) {
		throw new ValueError(
			proBuild
				? `farm_gpu: true is a lease option, and this launch carries its own ${pro.LEASE_FILE_ENV}.`
				: `farm_gpu: true needs a ${PRODUCT.title} Pro build: a standard build renders on this machine.`,
		);
	}
	if (Object.keys(proRequest).length && !leased) {
		throw new ValueError(
			proBuild
				? `profile, warm_plan, managed, pool_profile and hardware are lease options, and this launch carries its own ${pro.LEASE_FILE_ENV}.`
				: `profile, warm_plan, pool_profile and hardware need a ${PRODUCT.title} Pro build.`,
		);
	}
	// What the lease adds to the environment, after every launch rule.
	const proEnv: EnvVars = {};

	// Left to the draw, a Pro identity's OS is one Pro supports here: this
	// machine's, or Windows (pro.identityOses). Any other the caller names
	// launches with a warning, once it is drawn.
	if (proBuild && targetOsOption == null && cpu == null)
		targetOsOption = pro.identityOses();

	// This machine's class, sent with every mint (host_machine): read once, before the first.
	const machine = leased
		? utilsDeps.machineClass(
				presentedScreen(headless, virtual_display, env),
				renderingGpu(headless, virtual_display, env, resolvedExecutable),
			)
		: null;
	// A host profile presents this machine's hardware: nothing of it is drawn, unless the caller names some.
	let hostHardware = false;
	if (profile != null && proBuild) {
		if (typeof targetOsOption !== "string") {
			throw new ValueError(
				"A profile launch needs `os`: the one OS its identity presents.",
			);
		}
		checkValidOs(targetOsOption);
		if (
			fingerprint != null ||
			pyTruthy(fingerprint_preset) ||
			Object.keys(config).length ||
			passthrough.user_data_dir !== undefined ||
			passthrough.userDataDir !== undefined
		) {
			throw new ValueError(
				"A profile carries its own identity and browser state: pass no config, fingerprint, " +
					"fingerprint_preset or user_data_dir with it.",
			);
		}
		if (hardware === "host") {
			// Never on the farm: its hardware is this machine's, GPU included.
			if (farm_gpu)
				console.warn(
					`${PRODUCT.name}-pro: a host profile renders on this machine's own GPU; farm_gpu: true is ignored`,
				);
			proRequest.gpu = false;
			if (!(pro.RENDER_LOCAL_PREF in firefox_user_prefs))
				firefox_user_prefs[pro.RENDER_LOCAL_PREF] = true;
		} else {
			chooseRendering(
				OS_CODE[targetOsOption],
				farm_gpu,
				proRequest,
				firefox_user_prefs,
				i_know_what_im_doing,
			);
		}
		held.lease = await pro.acquire(
			proBuild,
			OS_CODE[targetOsOption],
			pro_key,
			proRequest,
			machine,
		);
		const { identity, userDataDir } = await openProfile(
			held.lease,
			firefoxVersion(resolvedExecutable),
		);
		if (identity.hardware === "host") {
			if (!(pro.RENDER_LOCAL_PREF in firefox_user_prefs))
				firefox_user_prefs[pro.RENDER_LOCAL_PREF] = true;
			const overrides = hostOverrides({
				screen,
				webgl_config,
				cpu,
				canvas_noise,
			});
			if (overrides.length)
				LeakWarning.warn(
					loadWarnings().host_profile_override.replace(
						"{options}",
						overrides.join(", "),
					),
					i_know_what_im_doing,
				);
			hostHardware = !overrides.length;
		}
		// The identity is the bundle's, whole: nothing is drawn for it here.
		config = identity.config;
		fingerprint = identity.fingerprint ?? undefined;
		targetOsOption = identity.os;
		ff_version = identity.ff_version;
		exclude_addons = identity.exclude_addons as DefaultAddon[];
		i_know_what_im_doing = true;
		Object.assign(firefox_user_prefs, identity.firefox_user_prefs);
		for (const key of Object.keys(identity.firefox_user_prefs)) {
			userPrefKeys.add(key);
		}
		passthrough.user_data_dir = userDataDir;
	}

	// Handle virtual display
	if (virtual_display) {
		env.DISPLAY = virtual_display;
		// Virtual display uses Xvfb (X11). If the host session forces Wayland via
		// env vars, GTK/Firefox may try Wayland and ignore DISPLAY.
		env.GDK_BACKEND = "x11";
		delete env.WAYLAND_DISPLAY;
		env.MOZ_ENABLE_WAYLAND = "0";
	}

	if (hostFingerprint) {
		if (leased) {
			// A Pro build starts with a lease, so a passthrough launch takes one
			// for this machine's own OS, rendered here: the page sees this machine.
			const hostOs = utilsDeps.hostOsKey();
			if (!hostOs) {
				throw new ValueError(
					`passthrough=True on a ${PRODUCT.title} Pro build needs a Windows, macOS or Linux host.`,
				);
			}
			proRequest.gpu = false;
			if (!(pro.RENDER_LOCAL_PREF in firefox_user_prefs))
				firefox_user_prefs[pro.RENDER_LOCAL_PREF] = true;
			held.lease = await pro.acquire(
				proBuild as pro.ProBuild,
				hostOs,
				pro_key,
				proRequest,
				machine,
			);
			proEnv[pro.LEASE_FILE_ENV] = held.lease.path;
			const egress = held.lease.grants.egress;
			if (egress) {
				proxy = {
					server: egress.server,
					username: egress.username,
					password: egress.password,
					bypass: "localhost,127.0.0.1,::1,*.local",
				};
			}
		}
		return passthroughOptions({
			resolvedExecutable,
			executable_path: executable_path as string | undefined,
			proxyWire,
			pro_key,
			proxy,
			proxy_dns,
			addons,
			exclude_addons,
			config,
			firefox_user_prefs,
			env,
			proEnv,
			args,
			headless,
			humanize,
			main_world_eval,
			allow_addon_new_tab,
			block_images,
			block_webrtc,
			block_webgl,
			disable_coop,
			enable_cache,
			i_know_what_im_doing,
			debug,
			passthrough,
			held,
		});
	}

	// Warn the user for manual config settings
	if (!i_know_what_im_doing) {
		warnManualConfig(config);
	}
	// Get the Firefox version
	let ffVersionStr: string;
	if (ff_version) {
		ffVersionStr = String(ff_version);
		LeakWarning.warn(loadWarnings().ff_version, i_know_what_im_doing);
	} else {
		ffVersionStr = resolveVerstr(executable_path).split(".")[0];
	}
	// Every GPU drawn or checked from here on (the OS for the CPU too) is one this Firefox reports.
	coherence.setFirefoxMajor(ffVersionStr);
	const osAsked = pyTruthy(targetOsOption);
	if (cpu !== undefined && cpu !== null) {
		targetOsOption = await osForCpu(cpu, targetOsOption);
	} else if (
		!osAsked &&
		!pyTruthy(webgl_config) &&
		config["navigator.userAgent"]
	) {
		// The rest of the identity is drawn for the OS the caller's user agent names.
		targetOsOption = OS_NAMES[determineUaOs(config["navigator.userAgent"])];
	}
	const callerKeys: ReadonlySet<string> = new Set(Object.keys(config));

	// Snapshot which domains the USER set before fingerprint generation fills in
	// the rest. The post-generation corrections below must only touch generated
	// values, never override what the user passed.
	const userSetNavigator = isDomainSet(config, "navigator.");
	const userSetArch = isDomainSet(
		config,
		"navigator.platform",
		"navigator.oscpu",
	);
	const userSetScreenWindow = isDomainSet(config, "screen.", "window.");
	const userSetMediaDevices = isDomainSet(config, "mediaDevices:");
	const userSetFonts = Boolean(fonts?.length) || isDomainSet(config, "fonts");
	const userSetVoices = isDomainSet(config, "voices", "voices:speechd");
	const userSetDnt = "navigator.doNotTrack" in config;
	const userSetGpc = "navigator.globalPrivacyControl" in config;
	const userSetAcceptEncoding = "headers.Accept-Encoding" in config;
	dropAudioSeed(config);

	// The salt that makes every seeded draw belong to this identity (see
	// fingerprints.identitySalt): stable when the caller pinned the identity --
	// a fingerprint, a preset object, or their own config naming the UA -- and
	// fresh otherwise.
	let salt: bigint | number;
	if (fingerprint != null) {
		salt = utilsDeps.identitySalt(fingerprint);
	} else if (isPlainObject(fingerprint_preset)) {
		salt = utilsDeps.identitySalt(fingerprint_preset);
	} else if ("navigator.userAgent" in config) {
		salt = utilsDeps.identitySalt({ ...config });
	} else {
		salt = utilsDeps.identitySalt();
	}

	// Assert the target OS is valid
	if (pyTruthy(targetOsOption)) {
		checkValidOs(targetOsOption as ListOrString);
	} else if (pyTruthy(webgl_config)) {
		// webgl_config requires OS to be set
		throw new ValueError("OS must be set when using webgl_config");
	}
	if (!proBuild) {
		targetOsOption = standardIdentityOs(
			targetOsOption,
			hostOsName(),
			warningText,
			i_know_what_im_doing,
			osAsked,
		) as typeof targetOsOption;
	}

	// The managed install is resolved lazily in Python (camoucat_path() may
	// download); here that download is async, so do it before any sync lookup.
	if (!executable_path) {
		await utilsDeps.ensureCamoucatInstalled();
	}
	warnIfPackageOutdated();

	// The default addons are the ones that build bundles, beside its binary
	await utilsDeps.addDefaultAddons(
		addons,
		exclude_addons,
		executable_path ? String(executable_path) : utilsDeps.launchPath(),
	);

	// Confirm all addon paths are valid
	if (addons.length) {
		utilsDeps.confirmPaths(addons);
		config.addons = addons;
	}

	// Generate a fingerprint
	let usedPreset = false;
	if (fingerprint != null) {
		// User passed a custom fingerprint
		if (!i_know_what_im_doing) {
			checkCustomFingerprint(fingerprint);
		}
	} else if (pyTruthy(fingerprint_preset)) {
		// User opted into real fingerprint presets
		const preset = isPlainObject(fingerprint_preset)
			? fingerprint_preset
			: await utilsDeps.getRandomPreset(targetOsOption, ffVersionStr);
		if (pyTruthy(preset)) {
			mergeInto(
				config,
				await utilsDeps.fromPreset(preset as any, ffVersionStr, salt),
			);
			usedPreset = true;
		}
	}

	// Bound the geometry to the real display. The generator only honours this
	// when its pool has a match, so it is re-applied after generation as well.
	// `headless` and "is there a display to probe" are separate questions.
	const screenCons: Screen | null = screen
		? toScreen(screen)
		: utilsDeps.hasDisplay(env)
			? utilsDeps.getScreenCons(headless)
			: null;

	// The window.* keys the caller sized: their own, and on a caller's screen or
	// window the ones window= gives the drawn fingerprint.
	const callerWindowKeys = new Set(
		[...callerKeys].filter((key) => key.startsWith("window.")),
	);

	if (hostHardware) {
		// A host profile presents this machine: its platform, user agent, cores,
		// screen, GPU and media devices are the browser's own, and none is drawn.
		// A window size is not hardware, so the caller's is kept.
		if (window) {
			config["window.outerWidth"] = Math.trunc(window[0]);
			config["window.outerHeight"] = Math.trunc(window[1]);
		}
	} else if (!usedPreset && fingerprint == null) {
		// Default: synthetic generation via fpgen (infinite unique fingerprints)
		fingerprint = await utilsDeps.generateFingerprint({
			screen: screenCons ?? undefined,
			window,
			os: targetOsOption,
		});
		if (window && userSetScreenWindow) {
			for (const box of ["outer", "inner"])
				for (const axis of ["Width", "Height"])
					callerWindowKeys.add(`window.${box}${axis}`);
		}
	}

	if (!usedPreset && fingerprint != null) {
		// Inject the generated fingerprint into the config
		mergeInto(config, utilsDeps.fromFpgen(fingerprint, ffVersionStr));
	}

	const targetOs = getTargetOs(config);
	if (!proBuild && !i_know_what_im_doing) {
		// A fingerprint or preset the caller passed names its own OS.
		refuseOtherOs([OS_NAMES[targetOs]], hostOsName(), warningText);
	}
	if (cpu !== undefined && cpu !== null) {
		Object.assign(config, coherence.resolveCpu(cpu, targetOs));
	}

	// The display scale is part of the drawn identity, as its screen is: a
	// MacBook's 1512x982 is only ever recorded at 2. fpgen.yml leaves it
	// unmapped, and unmapped the page reported this host's scale instead. A
	// drawn ratio no display offers is a browser zoom that shrank the CSS sizes
	// (1760x990 at 1.0909 is a 1920x1080 monitor at 110%): it moves to the
	// display's scale with the geometry rescaled, so the screen is the display
	// it was recorded on. Here, before the display clamp and the available
	// area are derived from it.
	if (
		!usedPreset &&
		fingerprint != null &&
		typeof fingerprint === "object" &&
		!userSetScreenWindow
	) {
		// A caller's layout.css.devPixelsPerPx is the scale the page renders
		// at, so a zoomed ratio moves to that: otherwise the page reports one
		// devicePixelRatio and matches another in matchMedia('(resolution)').
		const callerScale = Number(
			firefox_user_prefs["layout.css.devPixelsPerPx"] ?? -1,
		);
		coherence.claimDisplayScale(
			config,
			fingerprint as Record<string, any>,
			targetOs,
			callerScale > 0 ? callerScale : undefined,
		);
	}

	if (leased && !held.lease) {
		chooseRendering(
			targetOs,
			farm_gpu,
			proRequest,
			firefox_user_prefs,
			i_know_what_im_doing,
		);
	}
	if (leased && !held.lease && proRequest.gpu !== false && !block_webgl) {
		// The farm draws only the GPUs it has, so the identity claims one of them, and the mint names
		// it: the lease is drawn on that GPU, never on one the page's WebGL strings do not claim.
		const served = await pro.servedGpus(
			proBuild as pro.ProBuild,
			targetOs,
			pro_key,
		);
		if (served.size) {
			if (
				!pyTruthy(webgl_config) &&
				!(
					pyTruthy(config["webGl:vendor"]) && pyTruthy(config["webGl:renderer"])
				)
			) {
				const drawn = await utilsDeps.sampleWebglForScreen(
					targetOs,
					config["screen.width"],
					config["screen.height"],
					utilsDeps.identitySeed(config, salt),
					config["navigator.hardwareConcurrency"],
					config,
					served,
				);
				config["webGl:vendor"] = drawn["webGl:vendor"];
				config["webGl:renderer"] = drawn["webGl:renderer"];
			}
			// A caller's or a preset's pair the farm does not serve is refused by the mint, loudly.
			proRequest.persona = pyTruthy(webgl_config)
				? [(webgl_config as Gpu)[0], (webgl_config as Gpu)[1]]
				: [config["webGl:vendor"], config["webGl:renderer"]];
		}
	}
	if (leased) {
		held.lease ??= await pro.acquire(
			proBuild as pro.ProBuild,
			targetOs,
			pro_key,
			proRequest,
			machine,
		);
		proEnv[pro.LEASE_FILE_ENV] = held.lease.path;
		const grants = held.lease.grants;
		if (grants.egress) {
			proxy = {
				server: grants.egress.server,
				username: grants.egress.username,
				password: grants.egress.password,
				// The managed proxy refuses local destinations, so they go direct.
				bypass: "localhost,127.0.0.1,::1,*.local",
			};
			geoip ??= grants.egress.exit_ip ?? true;
		}
		// A profile's bundle leaves timezone and locale to the exit it runs behind.
		if (grants.profile) geoip ??= true;
		if (grants.gpu) {
			proEnv[pro.RENDER_FILE_ENV] = held.lease.renderPath as string;
			Object.assign(firefox_user_prefs, grants.gpu.prefs);
			for (const key of Object.keys(grants.gpu.prefs)) userPrefKeys.add(key);
			// The farm draws the canvas on the identity's own OS, so there is nothing to cover.
			canvas_noise ??= false;
			// The farm is reached directly: the page's proxy is for the page, and one that cannot reach
			// the render gateway leaves every farm call waiting on a route that never opens.
			if (proxy) {
				const farmHost = new URL(grants.gpu.render.endpoint).hostname;
				const bypass = (proxy.bypass ?? "").split(",").filter(Boolean);
				proxy = { ...proxy, bypass: [...bypass, farmHost].join(",") };
			}
		}
	}

	if (proxyWire !== undefined) {
		held.proxy ??= await ProxySession.open(proxyWire, pro_key);
		proxy = held.proxy.proxy();
		geoip ??= held.proxy.egress.exit_ip ?? true;
	}

	// A preset whose screen is a phone viewport is not a real desktop device.
	if (
		!hostHardware &&
		!userSetScreenWindow &&
		coherence.screenIsImplausible(config)
	) {
		coherence.repairScreenOrientation(config);
		utilsDeps.raiseScreenToModernFloor(config);
	}

	// Correct fingerprint inconsistencies that leak as headless /
	// impossible-geometry tells, unless the user is driving these themselves.
	if (!userSetArch && !hostHardware)
		utilsDeps.fixNavigatorArch(config, targetOs);
	if (!userSetNavigator && !hostHardware)
		utilsDeps.fixHardwareConcurrency(config, {}, targetOs);
	if (!userSetScreenWindow && !hostHardware) {
		// Lift netbook-era geometry to something current hardware reports,
		// before the display clamp below so a genuinely small real monitor still
		// wins (#729). Synthetic draws only: a preset is a real device.
		if (!usedPreset) {
			utilsDeps.raiseScreenToModernFloor(config);
		}
		// Headful on a real monitor only: this bound exists so the window fits
		// the screen it is drawn on. headless has no window to overflow, and
		// headless="virtual" reaches here as headless=false with a 1x1 Xvfb.
		if (headless === false && !virtual_display && screenCons) {
			const fit = physicalScale(config);
			utilsDeps.clampScreenToDisplay(
				config,
				(screenCons.maxWidth &&
					Math.trunc(screenCons.maxWidth / fit)) as number,
				(screenCons.maxHeight &&
					Math.trunc(screenCons.maxHeight / fit)) as number,
			);
		}
	}
	if (!hostHardware) {
		// The page reads the available screen and touch points baseline
		// protection reports for the claimed OS, whatever the config says, so a
		// caller's screen claims them too (daijro/camoucat#1131). Drawn window
		// values are then fitted inside it; the caller's own are kept.
		utilsDeps.followBaselineProtection(config, targetOs);
		const callerWindow = Object.fromEntries(
			[...callerWindowKeys]
				.filter((key) => key in config)
				.map((key) => [key, config[key]]),
		);
		utilsDeps.clampWindowDimensions(config);
		Object.assign(config, callerWindow);
		if (!userSetScreenWindow) utilsDeps.clampWindowPosition(config);
	}

	// Deliberately NOT setting window.history.length: browser/settings/camoucat.cfg runs
	// Firefox's stock max_entries, so the real value starts at 1 and grows with
	// each navigation; pinning it would contradict history.back().

	// Update fonts list
	if (fonts?.length) {
		config.fonts = fonts;
	}

	if (custom_fonts_only) {
		firefox_user_prefs["gfx.bundled-fonts.activate"] = 0;
		if (fonts?.length) {
			LeakWarning.warn(loadWarnings().custom_fonts_only, i_know_what_im_doing);
		} else {
			throw new ValueError(
				"No custom fonts were passed, but `custom_fonts_only` is enabled.",
			);
		}
	} else if (!userSetFonts || !pyTruthy(config.fonts)) {
		// Draw the font subset HERE, after every identity fix-up above, so the
		// seed sees the final UA/screen/cores/GPU: the same presented identity
		// always gets the same font list (#442/#765).
		const osName = OS_NAMES[targetOs] ?? "macos";
		try {
			config.fonts = utilsDeps.generateRandomFontSubset(
				osName,
				utilsDeps.identitySeed(config, salt),
				// host's own OS on macOS/Windows: the real system fonts are used
				// (font-hijacker.patch keeps the bundle inactive), so only the OS
				// base is claimed
				(targetOs === "mac" || targetOs === "win") &&
					utilsDeps.hostOsKey() === targetOs,
			);
		} catch (e) {
			if (!isPyError(e, "OSError", "ValueError")) throw e;
			FallbackWarning.warn(
				"Drawing the font list",
				`every font fonts.json lists for ${targetOs}`,
				e,
				config["navigator.userAgent"],
			);
			updateFonts(config, targetOs);
		}
	}

	// Draw the identity's media devices unless the caller set any mediaDevices:
	// key. An empty enumerateDevices() list is a headless tell; a wrong label
	// after a grant is a spoof tell.
	if (!userSetMediaDevices && !hostHardware) {
		await utilsDeps.setMediaDevicesDefaults(config, salt, camera ?? false);
	}

	// A caller's display ICC profile, which tagged images are converted to
	// (display_profile.ts).
	applyDisplayProfile(
		firefox_user_prefs,
		userPrefKeys,
		display_profile,
		utilsDeps.installDir(),
	);

	// Scrollbars: pin the look-and-feel to the claimed OS so headless == headed
	// == stock, and for Windows to the version the identity's font draw
	// presents (Win11 fonts with classic scrollbars is a pair no real machine
	// produces).
	if (targetOs === "win") {
		const presentedFonts: string[] = config.fonts || [];
		const windows11 =
			!presentedFonts.length ||
			presentedFonts.some((font) => WINDOWS_11_MARKER_FONTS.has(font));
		setInto(firefox_user_prefs, "ui.useOverlayScrollbars", windows11 ? 1 : 0);
	} else {
		setInto(firefox_user_prefs, "ui.useOverlayScrollbars", 1);
	}

	// Headless Firefox on Linux has no GTK: its look-and-feel is a table of
	// stand-ins a page reads. A ui.* pref comes before that table, so headless
	// reads what stock reads on the desktop a Linux identity claims
	// (headless-desktop.json). Headed, GTK gives the desktop's own values.
	if (
		headless === true &&
		targetOs === "lin" &&
		utilsDeps.hostOsKey() === "lin"
	) {
		for (const [pref, value] of Object.entries(HEADLESS_DESKTOP.lin.prefs)) {
			setInto(firefox_user_prefs, pref, value);
		}
	}

	// Stock doubles a wheel's lines on Windows and Linux and never on macOS, and
	// a page reads the result in deltaY (docs/input-dispatch.md).
	setInto(
		firefox_user_prefs,
		"mousewheel.system_scroll_override.enabled",
		targetOs !== "mac",
	);

	// Only macOS Firefox has -moz-osx-font-smoothing (and its -webkit- alias);
	// the host build decides, and a page that lists a style's properties sees it.
	setInto(
		firefox_user_prefs,
		"layout.css.osx-font-smoothing.enabled",
		targetOs === "mac",
	);

	// A Windows identity on another host: answers that come from the host
	// build's platform code are set to what stock Windows Firefox gives.
	if (targetOs === "win" && utilsDeps.hostOsKey() !== "win") {
		// Math.sin/cos/tan/pow as the Windows CRT computes them, to the last bit
		// (windows-crt-math.patch).
		setInto(firefox_user_prefs, "javascript.options.use_ucrt_math", true);

		// Keyboard: Windows' shortcut tables instead of GTK's text bindings, and
		// AltGr as keyCode 18 rather than 225 (windows-keyboard.patch).
		setInto(config, "input:windowsKeyboard", true);

		for (const [pref, value] of Object.entries(WINDOWS_BEHAVIOUR_PREFS)) {
			setInto(firefox_user_prefs, pref, value);
		}

		// WebCodecs H.264 encoding: Windows always has Media Foundation's
		// encoder, Linux Firefox only the system FFmpeg's. Not faked; see
		// launch_options in the Python launcher.
		if (utilsDeps.hostOsKey() === "lin" && !hasSystemAvcodec()) {
			LeakWarning.warn(loadWarnings().no_h264_encoder, i_know_what_im_doing);
		}

		// The scrollbars pinned above are drawn by the host build's theme (GTK's
		// 12 px where Windows 10 draws 17): draw Windows' own, 4 Windows 10 or
		// 5 Windows 11 (17 px: only Windows' build reads a system metric).
		const overlay = firefox_user_prefs["ui.useOverlayScrollbars"];
		setInto(
			firefox_user_prefs,
			"widget.non-native-theme.scrollbar.style",
			overlay ? 5 : 4,
		);
	}

	// Per-character font fallback, LINUX ONLY: with async fallback on, the
	// first measurement of a character only one bundled family provides returns
	// the primary family's .notdef. macOS must NOT get this.
	if (targetOs === "lin") {
		setInto(firefox_user_prefs, "gfx.font_rendering.fallback.async", false);
	}

	// Storage quota, from the host's own disk (see stockProfileDiskCapacityKb).
	const quotaLimitKb = utilsDeps.stockProfileDiskCapacityKb();
	if (quotaLimitKb) {
		setInto(firefox_user_prefs, QUOTA_FIXED_LIMIT_PREF, quotaLimitKb);
	}

	// navigator.doNotTrack and navigator.globalPrivacyControl are pref-backed in
	// Firefox; spoofing them anywhere else leaves the wire (or the worker)
	// contradicting the API (daijro/camoucat#760). A stock Firefox 152 reports
	// "unspecified" and false, so generated values are dropped unless the
	// caller set them explicitly. screen.colorDepth is left as drawn.
	if (!userSetDnt) {
		delete config["navigator.doNotTrack"];
	}
	if (!userSetGpc) {
		delete config["navigator.globalPrivacyControl"];
	}
	const dnt = config["navigator.doNotTrack"];
	firefox_user_prefs["privacy.donottrackheader.enabled"] =
		dnt != null && pyStr(dnt) === "1";
	const gpc = config["navigator.globalPrivacyControl"];
	firefox_user_prefs["privacy.globalprivacycontrol.enabled"] =
		gpc != null ? pyTruthy(gpc) : false;

	// Accept-Encoding: Firefox's own value is already what the identity claims,
	// so the generated header is dropped unless the caller set it.
	if (!userSetAcceptEncoding) {
		delete config["headers.Accept-Encoding"];
	}

	// A proxied identity is a machine at the exit: a real proxy resolves the
	// exit through itself whenever geoip is available (Python's launch_options).
	if (
		geoip == null &&
		allowGeoip() &&
		pyTruthy(proxy) &&
		!(proxy?.server ?? "").includes("localhost") &&
		!isDomainSet(config, "geolocation")
	) {
		geoip = true;
	}

	// Set geolocation
	if (pyTruthy(geoip)) {
		geoipAllowed(); // Assert that geoip is allowed

		let geoipIp: string;
		if (geoip === true) {
			// Find the user's IP address
			geoipIp = proxy
				? await utilsDeps.publicIp(ProxyHelper.asString(proxy))
				: await utilsDeps.publicIp();
		} else {
			geoipIp = geoip as string;
		}

		// Spoof WebRTC if not blocked
		if (!block_webrtc) {
			if (validIPv4(geoipIp)) {
				setInto(config, "webrtc:ipv4", geoipIp);
			} else if (validIPv6(geoipIp)) {
				setInto(config, "webrtc:ipv6", geoipIp);
			}
		}

		const geolocation = await utilsDeps.getGeolocation(geoipIp, geoip_db);
		const geoConfig = geolocation.asConfig();
		for (const [key, value] of Object.entries(geoConfig)) {
			setInto(config, key, value);
		}

		// Without a proxy, a site that has an IPv6 address sees this host's,
		// not the IPv4 address the identity was drawn from. Keep IPv6 only when
		// it places the host where the identity does; otherwise the browser
		// behaves as on an IPv4-only network.
		if (
			!proxy &&
			validIPv4(geoipIp) &&
			!(await keepsIPv6(geoConfig, geoip_db, i_know_what_im_doing))
		) {
			config["network:ipv4Only"] = true;
		}
	}

	// A page that receives a position without a prompt must also see
	// permissions.query({name: 'geolocation'}) report "granted" (#769).
	if ("geolocation:latitude" in config && "geolocation:longitude" in config) {
		setInto(firefox_user_prefs, "permissions.default.geo", 1);
	} else if (
		// Raise a warning when a proxy is being used without spoofing
		// geolocation. This warning cannot be ignored with i_know_what_im_doing.
		pyTruthy(proxy) &&
		!(proxy?.server ?? "").includes("localhost") &&
		!isDomainSet(config, "geolocation")
	) {
		LeakWarning.warn(loadWarnings().proxy_without_geoip);
	}

	// An HTTP proxy carries no UDP: WebRTC and HTTP/3 then act as on a machine
	// whose firewall drops every datagram, which few people's does. A SOCKS5
	// proxy with UDP ASSOCIATE sends them from the exit.
	if (proxy && proxyCarriesNoUdp(String(proxy.server ?? ""))) {
		LeakWarning.warn(loadWarnings().proxy_http_no_udp, i_know_what_im_doing);
	}

	await applyProxyDns(
		proxy_dns,
		proxy,
		config,
		firefox_user_prefs,
		pyTruthy(geoip),
	);

	// Set locale
	if (pyTruthy(locale)) {
		await handleLocales(locale as string | string[], config);
	}

	// Select the browser's UI locale to match the Intl locale. Always set: an
	// EMPTY value would follow the host OS locale.
	let requested: string;
	if (pyTruthy(config["locale:language"])) {
		requested = [
			config["locale:language"],
			config["locale:script"],
			config["locale:region"],
		]
			.filter((part) => pyTruthy(part))
			.join("-");
	} else {
		requested = "en-US";
	}
	setInto(firefox_user_prefs, "intl.locale.requested", requested);

	// Stock learns its home region from a network lookup this launch turns
	// off, and writes it here. Without it the search service offers the
	// region-less engine list and the DoH rollout never decides.
	if (pyTruthy(config["locale:region"])) {
		setInto(
			firefox_user_prefs,
			"browser.search.region",
			config["locale:region"],
		);
	}

	// Spoof the speech-synthesis voice list. This has to fail CLOSED: leaving
	// `voices` unset exposes every native voice on the box (#731). Drawn after
	// the locale is resolved: the Windows voice list is the display language's
	// pack.
	if (
		!userSetVoices ||
		(!("voices" in config) && !("voices:speechd" in config))
	) {
		const osNameV = OS_NAMES[targetOs] ?? "macos";
		let voiceLocale = config["navigator.language"];
		if (pyTruthy(config["locale:language"])) {
			voiceLocale = [config["locale:language"], config["locale:region"]]
				.filter((part) => pyTruthy(part))
				.join("-");
		}
		try {
			Object.assign(
				config,
				utilsDeps.drawVoiceConfig(
					osNameV,
					voiceLocale ?? null,
					utilsDeps.identitySeed(config, salt),
				),
			);
		} catch (e) {
			if (!isPyError(e, "OSError", "ValueError", "KeyError")) throw e;
			// An empty list still blocks the host's voices (see below), so a
			// generation failure degrades to "no voices" rather than "all of
			// the host's".
			FallbackWarning.warn(
				"Drawing the speech voices",
				"no speech voices",
				e,
				config["navigator.userAgent"],
			);
			config.voices = [];
		}
	}

	// Pin the block explicitly instead of relying on a non-empty list to imply
	// it. setInto leaves an explicit caller value alone.
	setInto(config, "voices:blockIfNotDefined", true);

	// humanize runs in the driver (_humanize_playwright.ts): checked here, and
	// nothing about it reaches the browser's config.
	normalize(humanize);

	// Enable the main world context creation
	if (main_world_eval) {
		setInto(config, "allowMainWorld", true);
	}

	// Allow addon open new tabs
	if (allow_addon_new_tab) {
		setInto(config, "allowAddonNewtab", true);
	}

	// Fresh profiles get a toggle's pref only when on. A persistent profile
	// may need the stock value written once to clear an earlier toggled value.
	if (block_images) {
		LeakWarning.warn(loadWarnings().block_images, i_know_what_im_doing);
	}
	if (disable_coop) {
		LeakWarning.warn(loadWarnings().disable_coop, i_know_what_im_doing);
	}
	const profileDir = (passthrough.user_data_dir ?? passthrough.userDataDir) as
		| string
		| undefined;
	for (const [on, pref, stock, toggled] of [
		[block_images, "permissions.default.image", 1, 2],
		[block_webrtc, "media.peerconnection.enabled", true, false],
		[
			disable_coop,
			"browser.tabs.remote.useCrossOriginOpenerPolicy",
			true,
			false,
		],
	] as [unknown, string, unknown, unknown][]) {
		setTogglePref(
			firefox_user_prefs,
			pref,
			Boolean(on),
			stock,
			toggled,
			profileDir,
		);
	}
	// A persistent context takes its context options here.
	if (passthrough.is_mobile || passthrough.isMobile) {
		LeakWarning.warn(loadWarnings().is_mobile, i_know_what_im_doing);
	}

	// Drop values the source supplied that this identity cannot keep, before the
	// WebGL pool below defers to them. Here, not earlier, because the check
	// reads the core count and the screen, which the launch replaces above.
	if (!hostHardware)
		warnKeptIncoherent(
			coherence.dropIncoherentSourceValues(config, targetOs, callerKeys),
		);

	const named = pyTruthy(webgl_config)
		? (webgl_config as Gpu)
		: [config["webGl:vendor"], config["webGl:renderer"]];
	const [coverCanvas, nativeGpu] = planRendering(
		targetOs,
		canvas_noise,
		named.every(pyTruthy) ? [named[0], named[1]] : null,
	);
	if (coverCanvas) {
		addCanvasPlaceholder(firefox_user_prefs);
		LeakWarning.warn(loadWarnings().canvas_noise, i_know_what_im_doing);
	}

	if (block_webgl) {
		firefox_user_prefs["webgl.disabled"] = true;
		LeakWarning.warn(loadWarnings().block_webgl, i_know_what_im_doing);
	} else if (nativeGpu) {
		// The browser reports its own GPU and WebGL parameters: no webGl:* key
		// and no WebGL pref, as stock Firefox on this machine.
	} else {
		let webglFp: Record<string, any>;
		const seed = () =>
			utilsDeps.identitySeed(config as Record<string, any>, salt);
		// A pair the caller named, or the preset's own GPU, keeps its name and
		// gets that device's recorded parameters. webglForGpu raises for a GPU
		// fpgen has never seen: the caller asked for something that does not exist.
		if (pyTruthy(webgl_config)) {
			const [vendor, renderer] = webgl_config as [string, string];
			webglFp = await utilsDeps.webglForGpu(targetOs, vendor, renderer, seed());
		} else if (
			pyTruthy(config["webGl:vendor"]) &&
			pyTruthy(config["webGl:renderer"])
		) {
			webglFp = await utilsDeps.webglForGpu(
				targetOs,
				config["webGl:vendor"],
				config["webGl:renderer"],
				seed(),
			);
		} else {
			// Synthetic path: keep the GPU coherent with the screen fpgen already
			// picked. Sampling the two independently yields pairs no real machine
			// ships -- a discrete desktop GPU behind a 1024x600 panel (#729).
			webglFp = await utilsDeps.sampleWebglForScreen(
				targetOs,
				config["screen.width"],
				config["screen.height"],
				seed(),
				config["navigator.hardwareConcurrency"],
				config,
			);
		}
		const enableWebgl2 = webglFp.webGl2Enabled;
		delete webglFp.webGl2Enabled;

		// Merge the WebGL fingerprint into the config
		mergeInto(config, webglFp);
		// Set the WebGL preferences
		mergeInto(firefox_user_prefs, {
			"webgl.enable-webgl2": enableWebgl2,
			"webgl.force-enabled": true,
		});
	}

	// The CPU follows the GPU, so it is drawn once the GPU is final. A CPU the
	// caller named that the GPU contradicts (a preset's, webgl_config's, the
	// host's) is no machine at all.
	if (cpu !== undefined && cpu !== null) {
		const conflict = coherence.cpuConflict(config, targetOs);
		if (conflict) throw new ValueError(`cpu=${pyRepr(cpu)}: ${conflict}`);
	}
	// A native identity computes as this machine's CPU does, as its GPU draws:
	// no CPU is drawn for it (general.cpu_identity stays 0), unless named.
	if (!nativeGpu || (cpu !== undefined && cpu !== null))
		setCpuDefault(config, targetOs, salt);

	// Every identity passes the whole-identity checks, whatever built it. The
	// pools are sampled independently, so a machine that never existed can be
	// assembled from parts that are each fine on their own. See coherence.ts.
	// A host profile's hardware is a real machine's, coherent by construction.
	const incoherent = hostHardware
		? []
		: coherence.apply(config, targetOs, callerKeys);
	warnKeptIncoherent(incoherent);
	if (incoherent.length && debug) {
		for (const violation of incoherent) {
			console.log(
				`Incoherent identity (${violation.rule}): ${violation.detail}`,
			);
		}
	}

	// The browser computes canvas, audio, Opus, wasm and NaNs as the claimed
	// CPU does (cpu-identity.patch). A build without the patch ignores the pref
	// and computes as the host does.
	const cpuPref = cpuIdentityPref(config);
	if (cpuPref && !("general.cpu_identity" in firefox_user_prefs)) {
		firefox_user_prefs["general.cpu_identity"] = cpuPref;
	}
	if (
		vpxRealtimeOnly(config, targetOs) &&
		!("media.libvpx.realtime_only" in firefox_user_prefs)
	) {
		firefox_user_prefs["media.libvpx.realtime_only"] = true;
	}

	// Render at the claimed display scale, so (resolution) and the CSS geometry
	// agree with devicePixelRatio as on the real machine (#933). That includes 1:
	// on a HiDPI host the host's own scale would otherwise reach (resolution).
	const dpr = Number(config["window.devicePixelRatio"]);
	if (dpr && !("layout.css.devPixelsPerPx" in firefox_user_prefs)) {
		firefox_user_prefs["layout.css.devPixelsPerPx"] = String(dpr);
	}
	if (headless === false && !virtual_display && screenCons) {
		const fit = physicalScale(config, firefox_user_prefs);
		for (const [axis, cap] of [
			["Width", screenCons.maxWidth],
			["Height", screenCons.maxHeight],
		] as const) {
			const size = config[`window.outer${axis}`];
			if (cap && size && size * fit > cap) {
				throw new Error(
					`window.outer${axis} ${size} at display scale ${fit} needs ${size * fit} pixels, ` +
						`but this monitor has ${cap}. Pass a smaller screen and window, or run headless.`,
				);
			}
		}
	}

	if (!nativeGpu)
		setWebgpu(firefox_user_prefs, targetOs, [
			config["webGl:vendor"],
			config["webGl:renderer"],
		]);

	// Cache previous pages, requests, etc (uses more memory)
	if (enable_cache) {
		mergeInto(firefox_user_prefs, CACHE_PREFS);
	}

	// Print the config if debug is enabled
	if (debug) {
		console.log("[DEBUG] Config:");
		console.log(inspect(config, { depth: null, sorted: true }));
	}

	applyLaunchRules(
		targetOs,
		config,
		firefox_user_prefs,
		userPrefKeys,
		env,
		executable_path,
	);

	// Validate the config
	warnIfExecutablePredatesPlaywright(executable_path);
	utilsDeps.validateConfig(config, executable_path);

	// A SOCKS5 proxy's credentials go to Juggler, not through Playwright, which
	// refuses them (socks5Auth).
	const [launchProxy, proxyAuth] = socks5Auth(proxy);

	// Prepare environment variables to pass to Camoucat
	const envVars: EnvVars = {
		...utilsDeps.getEnvVars(config, targetOs, executable_path),
		...getPrefEnvVars(firefox_user_prefs),
		...(proxyAuth ? proxyAuthEnv(proxyAuth) : {}),
		...env,
	};
	Object.assign(envVars, proEnv);

	const result: Record<string, any> = {
		executablePath: resolvedExecutable,
		args,
		env: envVars,
		firefoxUserPrefs: firefox_user_prefs,
		headless,
		...passthrough,
	};
	// Only include proxy if it's set (Playwright validates this)
	// https://github.com/coryking/camoufox/commit/1336e8e509e8c12a896a09d9ee51f131f739f106
	// Thanks @coryking
	if (launchProxy != null) {
		result.proxy = launchProxy;
	}

	return result;
}
