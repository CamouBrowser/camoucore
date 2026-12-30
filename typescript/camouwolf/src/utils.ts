/**
 * Launch-option assembly, the twin of python/camouwolf/src/utils.py:
 * launchOptions() must return what launch_options() does
 * (tests/launch-golden.test.ts). `utilsDeps` holds what the Python tests
 * monkeypatch.
 */

import { spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { inspect } from "node:util";
import {
	ensureModel,
	ValueError as FpgenValueError,
	InvalidConstraints,
	RestrictiveConstraints,
} from "../../core/src/browserforge-model.js";
import * as cpuAffinity from "../../core/src/cpu_affinity.js";
import { hasDisplay, largestDisplay } from "../../core/src/display.js";
import { geoipAllowed, getGeolocation } from "../../core/src/geolocation.js";
import {
	type ProxyConfig,
	ProxyHelper,
	publicIP,
	publicIPv6,
	validIPv4,
} from "../../core/src/ip.js";
import {
	isProBuild,
	proRenders,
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
import { applyDefaults, loadDefaults } from "../../core/src/settings.js";
import { Telemetry, telemetryEnabled } from "../../core/src/telemetry.js";
import { VirtualDisplay } from "../../core/src/virtdisplay.js";
import { LIBRARY_VERSION } from "./__version__.js";
import { addDefaultAddons, confirmPaths, type DefaultAddon } from "./addons.js";
import * as clienthints from "./clienthints.js";
import * as coherence from "./coherence.js";
import { attachDriverDefaults } from "./driver_defaults.js";
import {
	IncoherentIdentity,
	InvalidOS,
	InvalidPropertyType,
	NonChromeFingerprint,
	NotImplementedError,
	ProNotAvailable,
	RuntimeError,
	UnknownIPLocation,
	UnknownProperty,
	UnsupportedOSSpoof,
	ValueError,
} from "./exceptions.js";
import {
	clampScreenToDisplay,
	clampWindowDimensions,
	clampWindowPosition,
	DEFAULT_MEDIA_DEVICES,
	drawDeviceMemory,
	ESSENTIAL_FONTS,
	fingerprintOs,
	fitMacScreen,
	fixHardwareConcurrency,
	fixScreenNoTaskbar,
	fromFpgen,
	generateFingerprint,
	type HostCpu,
	handleWindowSize,
	OS_KEYS,
	OS_NAMES,
	raiseScreenToModernFloor,
	reportedCores,
	Screen,
	snapWindowToDevicePixels,
	windowSwitchBounds,
} from "./fingerprints.js";
import { GPU_SWITCHES, GpuDisplay, selectGpu } from "./gpudisplay.js";
import { hostGpu, rendersOnHardware } from "./host_rendering.js";
import { type HumanizeSetting, normalize } from "./humanize.js";
import { getActivePath } from "./multiversion.js";
import { DEFAULTS_FILE, INSTALL_DIR, loadDataFile, OS_NAME } from "./paths.js";
import {
	buildFile,
	ensureBrowserProfileDir,
	ensureCamouwolfInstalled,
	installedVerStr,
	launchPath,
	selectedLaunchPath,
	warnIfPackageOutdated,
} from "./pkgman.js";
import {
	checkServed,
	RENDER_FILE_ENV,
	readBuild,
	refuseLocalRendering,
	servedGpus,
	takeLease,
} from "./pro.js";
import { PRODUCT } from "./product.js";
import {
	comparePyStr,
	isPlainObject,
	num,
	PyFloat,
	pyRepr,
	pyStr,
	pyStrRepr,
	pyTruthy,
	pyTypeName,
} from "./pycompat.js";
import {
	auditSwitches,
	HEADLESS_GPU_SWITCH,
	IGNORED_DEFAULT_ARGS,
	LAUNCHER_DISABLED_FEATURES,
	mergeListSwitches,
	PLAYWRIGHT_HEADLESS_ARGS,
	SOFTWARE_WEBGL_SWITCH,
} from "./switches.js";
import { LeakWarning, loadWarnings, warn, warningText } from "./warnings.js";
import { chromeGpus, readoutNames, usableGpu } from "./webgl.js";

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

type Config = Record<string, any>;
export type TargetOS = clienthints.OsKey;
export type OsName = "windows" | "macos" | "linux";
export type EnvVars = Record<string, string | number | boolean | undefined>;

/** System colours of each OS's default theme, by OS name. */
export const SYSTEM_COLORS: Readonly<Record<string, Record<string, number>>> =
	loadDataFile<Record<string, Record<string, number>>>(
		"data/system-colors.json",
	);

/**
 * How many fingerprints to draw before giving up on one whose GPU the identity
 * can claim. fpgen's GPU condition already excludes software renderers, so a
 * redraw only happens for a record whose ANGLE backend its own OS never uses.
 */
export const MAX_FINGERPRINT_DRAWS = 20;

export const FONT_FILE_SUFFIXES: readonly string[] = [
	".ttf",
	".otf",
	".ttc",
	".woff",
	".woff2",
	".pfb",
];

/** What the launch reads from the host; the tests replace these. */
export const utilsDeps = {
	osName: (): TargetOS => OS_NAME,
	installDir: (): string => INSTALL_DIR,
	/** os.environ, for CAMOUWOLF_EXECUTABLE_PATH and the default `env`. */
	environ: (): NodeJS.ProcessEnv => process.env,
	hasDisplay,
	largestDisplay,
	/** Overrides for the host CPU probes of fixHardwareConcurrency. */
	hostCpu: (): HostCpu => ({}),
	/** The host's CPU architecture, as os.arch() names it. */
	hostArch: (): string => os.arch(),
	print: (line: string): void => {
		process.stdout.write(`${line}\n`);
	},
	ensureBrowserProfileDir,
	ensureCamouwolfInstalled,
	warnIfPackageOutdated,
	addDefaultAddons,
	confirmPaths,
	getActivePath,
	installedVerStr: (): string => installedVerStr(),
	launchPath,
	selectedLaunchPath,
	/** fpgen's model is fetched on first use, like Python's. */
	ensureModel: async (): Promise<void> => {
		await ensureModel();
	},
	generateFingerprint,
	chromeGpus,
	hostGpu,
	/** A launch's canvas farbling token: 128 random bits, like Brave's. */
	farblingToken: (): string => randomBytes(16).toString("hex"),
	publicIp: publicIP,
	publicIpv6: publicIPv6,
	geoipAllowed,
	getGeolocation,
	selectGpu,
};

/*
 * Environment: the identity travels in CAMOU_CONFIG_<n>, never in argv.
 */

/** What orjson.dumps refuses, as its error text; null when serializable. */
function unserializable(value: unknown): string | null {
	if (value === undefined) return "Type is not JSON serializable: undefined";
	if (value === null) return null;
	if (typeof value === "function" || typeof value === "symbol")
		return `Type is not JSON serializable: ${typeof value}`;
	if (typeof value === "number" && !Number.isFinite(value)) return null;
	if (typeof value !== "object" || value instanceof PyFloat) return null;
	if (Array.isArray(value)) {
		for (const item of value) {
			const problem = unserializable(item);
			if (problem) return problem;
		}
		return null;
	}
	if (!isPlainObject(value)) {
		return `Type is not JSON serializable: ${value.constructor?.name ?? "object"}`;
	}
	for (const item of Object.values(value)) {
		const problem = unserializable(item);
		if (problem) return problem;
	}
	return null;
}

/**
 * The bundled font directories an identity on `osDir` may see.
 *
 * fontconfig scans a <dir> recursively, so the parent is never named when the
 * bundle is split by OS: it would make every other OS's files candidates for
 * glyph fallback.
 */
function fontScanDirs(fontsDir: string, osDir: string): string[] {
	const groupsPath = path.join(fontsDir, "groups.json");
	const osKey = Object.hasOwn(OS_KEYS, osDir) ? OS_KEYS[osDir] : undefined;
	if (osKey && fs.existsSync(groupsPath)) {
		let readBy: unknown[] = [];
		try {
			const parsed = JSON.parse(fs.readFileSync(groupsPath, "utf8"));
			readBy = parsed?.readBy?.[osKey] ?? [];
		} catch {
			readBy = [];
		}
		const dirs = readBy
			.map((g) => path.join(fontsDir, String(g)))
			.filter((d) => isDir(d));
		if (dirs.length) return dirs;
	}
	if (isDir(path.join(fontsDir, osDir))) return [path.join(fontsDir, osDir)];
	return [fontsDir];
}

/** os.walk(): symlinked directories are listed, not entered. */
function hasFonts(directories: readonly string[]): boolean {
	const walk = (directory: string): boolean => {
		let entries: fs.Dirent[];
		try {
			entries = fs.readdirSync(directory, { withFileTypes: true });
		} catch {
			return false;
		}
		const subdirs: string[] = [];
		for (const entry of entries) {
			const full = path.join(directory, entry.name);
			if (entry.isDirectory()) {
				subdirs.push(full);
				continue;
			}
			if (entry.isSymbolicLink() && isDir(full)) continue;
			const lowered = entry.name.toLowerCase();
			if (FONT_FILE_SUFFIXES.some((suffix) => lowered.endsWith(suffix)))
				return true;
		}
		return subdirs.some(walk);
	};
	return directories.some(walk);
}

/**
 * A runtime fontconfig for an identity on `osDir` ('linux', 'macos',
 * 'windows'), from the bundle beside the binary; null when the bundle ships no
 * fonts for that OS.
 *
 * The bundled fonts.conf names its font directory relative to the working
 * directory, which breaks when the launcher runs anywhere else, so a copy with
 * absolute paths is written to the cache directory (not into the bundle, which
 * is commonly read-only at launch). Loaded through FONTCONFIG_FILE it is the
 * only config: the host's /etc/fonts rules, and so the host's fonts, are not
 * read.
 */
export function generateFontconfig(
	executablePath: string,
	osDir: string,
): string | null {
	const fontsConf = buildFile(
		executablePath,
		path.join("fontconfig", osDir, "fonts.conf"),
	);
	const fontsDir = buildFile(executablePath, "fonts");
	if (!fs.existsSync(fontsConf)) return null;
	const scanDirs = fontScanDirs(fontsDir, osDir);
	// A bundle whose fonts were not restored still ships fonts.conf. Loading it
	// would leave the browser with no fonts at all.
	if (!hasFonts(scanDirs)) return null;

	const content = fs
		.readFileSync(fontsConf, "utf8")
		.replaceAll('<dir prefix="cwd">fonts</dir>', () =>
			scanDirs.map((d) => `<dir>${d}</dir>`).join("\n\t"),
		);
	const cacheDir = path.join(utilsDeps.installDir(), "fontconfig");
	fs.mkdirSync(cacheDir, { recursive: true });
	const digest = createHash("sha256")
		.update(content)
		.digest("hex")
		.slice(0, 12);
	const runtimeConf = path.join(cacheDir, `fonts-${digest}.conf`);
	if (!fs.existsSync(runtimeConf)) fs.writeFileSync(runtimeConf, content);
	return runtimeConf;
}

/**
 * The config as CAMOU_CONFIG_1..N environment variables.
 *
 * Windows limits one variable to 32767 characters and, through some launch
 * paths, to 2047, so the JSON is split there; elsewhere at 32767.
 */
export function configEnvVars(
	configMap: Config,
	chunkSize?: number | null,
): Record<string, string> {
	const problem = unserializable(configMap);
	if (problem) {
		throw new InvalidPropertyType(
			`The config cannot be serialized to JSON: ${problem}`,
		);
	}
	const configStr = configJson(configMap);
	const size = chunkSize ?? (utilsDeps.osName() === "win" ? 2047 : 32767);
	const out: Record<string, string> = {};
	chunkCodePoints(configStr, size).forEach((chunk, i) => {
		out[`CAMOU_CONFIG_${i + 1}`] = chunk;
	});
	return out;
}

/**
 * Gets the environment variables for Camouwolf: the config, and what the
 * identity's OS needs from the process environment.
 *
 * `executablePath` is the executable about to launch; its bundle's fontconfig
 * is used.
 */
export function getEnvVars(
	configMap: Config,
	userAgentOs: TargetOS,
	executablePath?: string | null,
): Record<string, string> {
	const envVars: Record<string, string> = configEnvVars(configMap);
	const osName = utilsDeps.osName();

	// Windows resolves the sin/cos/atan2 behind DOMMatrix.rotate and canvas
	// ctx.rotate to ucrtbase; every other host resolves them to its own libm,
	// which disagrees by 1 ULP. The browser carries a bit-exact replica behind
	// this variable (browser/patches/0018-ucrt-math.patch). An environment
	// variable because every process needs the answer, before any config exists.
	if (userAgentOs === "win" && osName !== "win") {
		envVars.CAMOUWOLF_UCRT_MATH = "1";
	}

	// The browser installs `timezone` as its renderers' host zone (patch 0006).
	// TZ says the same to every other process of the browser, and to ICU before
	// any config is parsed, so no process can answer with the host's zone.
	// Windows does not read TZ.
	const timezone = configMap.timezone;
	if (pyTruthy(timezone) && osName !== "win") envVars.TZ = timezone;

	if (osName === "lin" && executablePath) {
		const fontconfig = generateFontconfig(
			executablePath,
			OS_NAMES[userAgentOs],
		);
		if (fontconfig) envVars.FONTCONFIG_FILE = fontconfig;
	}
	return envVars;
}

/*
 * Config validation
 */

interface PropertyEntry {
	property: string;
	type: string;
}

/**
 * Loads the config schema: property -> its entry. A build that ships its own
 * properties.json beside the binary is validated against that one; otherwise
 * the schema packaged with this library is used.
 */
function loadProperties(
	executablePath?: string | null,
): Record<string, PropertyEntry> {
	let propList: PropertyEntry[] | undefined;
	if (executablePath) {
		const shipped = buildFile(executablePath, "properties.json");
		if (fs.existsSync(shipped))
			propList = JSON.parse(fs.readFileSync(shipped, "utf8"));
	}
	propList ??= loadDataFile<PropertyEntry[]>("data/properties.json");
	const out: Record<string, PropertyEntry> = {};
	for (const prop of propList) out[prop.property] = prop;
	return out;
}

/**
 * Validates the config map: every key must be one the browser reads, with a
 * value of its type. An unknown key throws UnknownProperty.
 */
export function validateConfig(
	configMap: Config,
	executablePath?: string | null,
): void {
	const properties = loadProperties(executablePath);

	for (const [key, value] of Object.entries(configMap)) {
		const entry = Object.hasOwn(properties, key) ? properties[key] : undefined;
		if (!entry) {
			throw new UnknownProperty(
				`Unknown property '${key}': this Camouwolf build reads no such config key. ` +
					`Known properties: ${Object.keys(properties).sort(comparePyStr).join(", ")}`,
			);
		}
		const expectedType = entry.type;
		if (!validateType(value, expectedType)) {
			throw new InvalidPropertyType(
				`Invalid type for property ${key}. Expected ${expectedType}, got ${pyTypeName(value)}`,
			);
		}
		if (
			expectedType === "array" &&
			!(value as unknown[]).every((item) => typeof item === "string")
		) {
			throw new InvalidPropertyType(
				`Invalid type for property ${key}. Expected an array of strings.`,
			);
		}
		if (key === "timezone") {
			validateTimezone(value);
		}
		if (key === "webGl:parameters" || key === "webGl2:parameters") {
			validateWebglParameters(key, value);
		}
		if (key === "systemColors") {
			const allInts = Object.values(value).every(
				(v) =>
					typeof v === "bigint" ||
					(typeof v === "number" && Number.isInteger(v)),
			);
			if (!allInts) {
				throw new InvalidPropertyType(
					"Invalid systemColors: every value must be an 0xRRGGBB integer.",
				);
			}
		}
	}
}

/**
 * Every entry is a decimal pname and a scalar, or a list of 2 to 4 numbers
 * (the typed arrays getParameter returns); the browser reads nothing else.
 */
export function validateWebglParameters(key: string, parameters: Config): void {
	const isNumber = (v: unknown) =>
		typeof v === "number" || typeof v === "bigint" || v instanceof PyFloat;
	for (const [pname, value] of Object.entries(parameters)) {
		if (!/^\p{Nd}+$/u.test(pname)) {
			throw new InvalidPropertyType(
				`Invalid ${key} key ${pyStrRepr(pname)}: expected a decimal GLenum.`,
			);
		}
		const scalar =
			typeof value === "boolean" ||
			typeof value === "string" ||
			isNumber(value);
		const array =
			Array.isArray(value) &&
			value.length >= 2 &&
			value.length <= 4 &&
			value.every(isNumber);
		if (!scalar && !array) {
			throw new InvalidPropertyType(
				`Invalid ${key}[${pname}]: expected a number, boolean, string or a list of 2 to 4 numbers, ` +
					`got ${pyTypeName(value)}.`,
			);
		}
	}
}

/** Validates the type of the value. */
export function validateType(value: unknown, expectedType: string): boolean {
	if (expectedType === "bool") return typeof value === "boolean";
	if (typeof value === "boolean") return false;
	const isNumber =
		typeof value === "number" ||
		typeof value === "bigint" ||
		value instanceof PyFloat;
	// isinstance(value, int) or (isinstance(value, float) and value.is_integer())
	const integral =
		typeof value === "bigint" || (isNumber && Number.isInteger(num(value)));
	switch (expectedType) {
		case "str":
			return typeof value === "string";
		case "int":
			return integral;
		case "uint":
			return integral && Number(num(value)) >= 0;
		case "double":
			return isNumber;
		case "array":
			return Array.isArray(value);
		case "dict":
			return isPlainObject(value);
		default:
			return false;
	}
}

/*
 * Identity helpers
 */

/**
 * Gets the OS from the config if the user agent is set, otherwise returns the
 * OS of the current system.
 */
export function getTargetOs(config: Config): TargetOS {
	const userAgent = config["navigator.userAgent"];
	if (pyTruthy(userAgent)) {
		const target = clienthints.uaOs(pyStr(userAgent));
		if (!target) {
			throw new ValueError("Could not determine OS from user agent");
		}
		return target;
	}
	return utilsDeps.osName();
}

/** Checks if the target OS is valid. */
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
	// Assert that the OS is supported by Camouwolf
	if (!["windows", "macos", "linux"].includes(osValue)) {
		throw new InvalidOS(`Camouwolf does not support the OS: '${osValue}'`);
	}
}

/** Refuse an identity on an OS the browser at `browserBinary` does not render here. */
export function checkOsPolicy(
	names: readonly string[],
	accepted: boolean | null | undefined,
	browserBinary: string,
): void {
	if (accepted) return;
	const host = OS_NAMES[utilsDeps.osName()];
	const rendered = isProBuild(browserBinary) ? proRenders(host) : [host];
	refuseOtherOs(
		names.filter((name) => !rendered.includes(name)),
		host,
		warningText,
	);
}

/** dict.setdefault() */
function setDefault(target: Config, key: string, value: unknown): void {
	if (!(key in target)) target[key] = value;
}

const PRO_NOT_AVAILABLE =
	"rendering='pro' draws on a real GPU in the render farm, which needs Camouwolf Pro. Camouwolf Pro " +
	"is not out yet; it will need a subscription. Until then use rendering='host' (this machine's own " +
	"GPU, or software rendering) or rendering='spoofed' (another GPU's name, which a page can disprove).";

/**
 * Refuse an identity Camouwolf Pro does not draw, whoever names it: `os`, the
 * fingerprint or the user agent in `config`. Accepting the leaks does not help,
 * since the browser has nothing else to draw it with.
 */
function checkProIdentity(
	os: ListOrString,
	config: Config,
	fingerprint: Record<string, any> | null | undefined,
): void {
	const claimed: unknown[] = [os].flat().map((name) => OS_KEYS[name]);
	if (fingerprint != null) claimed.push(fingerprintOs(fingerprint));
	if (config["navigator.userAgent"]) claimed.push(getTargetOs(config));
	if (utilsDeps.osName() !== "lin" || claimed.some((key) => key !== "win")) {
		throw new UnsupportedOSSpoof(
			"Camouwolf Pro draws a Windows identity on a Linux machine, and no other. " +
				"Leave `os` out, or launch a standard build.",
		);
	}
}

/**
 * Warns for each coherence violation the launch left in place because the
 * caller set the values involved. Camouwolf does not overwrite what the caller
 * passed, but an identity no real machine presents is detectable.
 */
/** Refuse a `rendering` this launch's other options rule out. Whether the build
 * has it is launchOptions' to say, once it knows the build. */
function checkRendering(
	rendering: string | null | undefined,
	passthrough: boolean,
	namesHardware: Record<string, unknown>,
): void {
	if (rendering === undefined || rendering === null) return;
	if (!["host", "spoofed", "pro"].includes(rendering)) {
		throw new ValueError(
			`rendering=${pyRepr(rendering)}: expected 'host', 'spoofed' or 'pro'`,
		);
	}
	if (rendering === "pro") return;
	if (passthrough) {
		throw new ValueError(
			`rendering=${pyRepr(rendering)} sets an identity, which passthrough=True launches without`,
		);
	}
	const named = Object.keys(namesHardware).filter((name) =>
		pyTruthy(namesHardware[name]),
	);
	if (rendering === "host" && named.length) {
		throw new ValueError(
			`rendering='host' claims this machine's own GPU; it cannot be combined with ${named.join(", ")}`,
		);
	}
}

/**
 * Draw navigator.deviceMemory again when the core count it was drawn beside
 * changed.
 *
 * Memory and cores are one machine's: a record's 0.5 GB beside the host's 16
 * cores is a machine nobody owns. A memory the caller set is theirs, and the
 * coherence check reports it.
 */
export function redrawDeviceMemory(
	config: Config,
	targetOs: string,
	drawnCores: unknown,
	callerKeys: ReadonlySet<string>,
): void {
	if (
		callerKeys.has("navigator.deviceMemory") ||
		config["navigator.deviceMemory"] == null
	) {
		return;
	}
	const cores = config["navigator.hardwareConcurrency"];
	if (cores === drawnCores && !coherence.deviceMemoryMisfit(config, targetOs)) {
		return;
	}
	const floor = coherence.minDeviceMemory(
		targetOs,
		cores,
		config["webGl:renderer"],
	);
	const memory = drawDeviceMemory(
		targetOs,
		num(cores),
		(value) =>
			typeof value === "number" &&
			coherence.PLAUSIBLE_DEVICE_MEMORY.includes(value) &&
			value >= floor,
	);
	config["navigator.deviceMemory"] = memory ?? floor;
}

export function warnKeptIncoherent(violations: coherence.Violation[]): void {
	for (const violation of violations) {
		if (!violation.kept.length) continue;
		const keys = violation.kept.join(", ");
		warn(
			loadWarnings()
				.caller_value_incoherent.replaceAll("{keys}", () => keys)
				.replaceAll("{detail}", () => violation.detail),
			"LeakWarning",
		);
	}
}

/**
 * Warns the user if they are manually setting properties that Camouwolf
 * already sets internally.
 */
export function warnManualConfig(config: Config): void {
	if (isDomainSet(config, "navigator.languages"))
		LeakWarning.warn(loadWarnings().locale, false);
	if (isDomainSet(config, "geolocation:", "timezone"))
		LeakWarning.warn(loadWarnings().geolocation, false);
	if (
		Object.keys(config).some(
			(key) =>
				(key.startsWith("navigator.") || key.startsWith("userAgentData.")) &&
				key !== "navigator.languages",
		)
	) {
		LeakWarning.warn(loadWarnings().navigator, false);
	}
	if (isDomainSet(config, "screen.", "window."))
		LeakWarning.warn(loadWarnings().viewport, false);
}

/**
 * Asserts that the passed fingerprint is a Chrome fingerprint, and warns the
 * user that passing their own fingerprint is not recommended.
 */
export function checkCustomFingerprint(fingerprint: Config): void {
	const navigator = pyTruthy(fingerprint.navigator)
		? fingerprint.navigator
		: {};
	const userAgent: string = pyTruthy(navigator.userAgent)
		? pyStr(navigator.userAgent)
		: "";
	if (
		!userAgent.includes("Chrome/") ||
		/Edg\/|OPR\/|Firefox\//.test(userAgent)
	) {
		throw new NonChromeFingerprint(
			"This fingerprint is not from Chrome " +
				`(user agent: ${pyStrRepr(userAgent || "none")}). Camouwolf is Chromium; a fingerprint from another ` +
				'browser WILL lead to detection. Generate one with fpgen and browser="Chrome".',
		);
	}
	LeakWarning.warn(loadWarnings().custom_fingerprint, false);
}

/**
 * The Chromium version ('152.0.7977.42') of the build about to launch.
 *
 * The named executable's own version.json, or what the binary answers to
 * --version; the installed release when no executable is named. A build that
 * states no version throws, since claiming another build's would leak in the
 * user agent and the client hints.
 */
export function resolveVersion(executablePath?: string | null): string {
	if (!executablePath) return utilsDeps.installedVerStr().split("-", 1)[0];
	const versionFile = buildFile(executablePath, "version.json");
	if (fs.existsSync(versionFile)) {
		const version = JSON.parse(fs.readFileSync(versionFile, "utf8"))?.version;
		if (typeof version === "string" && /^\d+(\.\d+){1,3}$/.test(version))
			return version;
	}
	const result = spawnSync(executablePath, ["--version"], {
		encoding: "utf8",
		timeout: 30_000,
	});
	if (result.error) {
		throw new ValueError(
			`Could not read the Chromium version of ${executablePath}: ${result.error.message}`,
			{ cause: result.error },
		);
	}
	const match = /\d+\.\d+\.\d+\.\d+/.exec(result.stdout ?? "");
	if (!match) {
		throw new ValueError(
			`${executablePath} states no Chromium version: it has no version.json beside it and ` +
				"answered --version with nothing recognisable.",
		);
	}
	return match[0];
}

/**
 * The browser interface of the build about to launch: its version.json's
 * `interface`, which an install records from its release's manifest. A build
 * that states none is interface 1, as a release from before manifests is.
 */
export function browserInterface(executablePath: string): number {
	const versionFile = buildFile(executablePath, "version.json");
	if (!fs.existsSync(versionFile)) return 1;
	return Number(
		JSON.parse(fs.readFileSync(versionFile, "utf8"))?.interface ?? 1,
	);
}

/**
 * What the build claims to be: "chromium" for the public build, "chrome" for
 * one built with Chrome emulation (version.json's `product`).
 */
export function buildProduct(executablePath: string): string {
	const versionFile = buildFile(executablePath, "version.json");
	if (!fs.existsSync(versionFile)) return "chromium";
	return (
		JSON.parse(fs.readFileSync(versionFile, "utf8"))?.product ?? "chromium"
	);
}

/**
 * The navigator.keyboard.getLayoutMap() of a US QWERTY keyboard on the target
 * OS, as "code=key" entries. null on macOS, where the host's map is left as it
 * is.
 */
export function keyboardLayoutMap(targetOs: string): string[] | null {
	if (targetOs === "mac") return null;
	return [
		...Array.from(
			"abcdefghijklmnopqrstuvwxyz",
			(c) => `Key${c.toUpperCase()}=${c}`,
		),
		...Array.from("0123456789", (d) => `Digit${d}=${d}`),
		"Backquote=`",
		"Minus=-",
		"Equal==",
		"BracketLeft=[",
		"BracketRight=]",
		"Backslash=\\",
		"Semicolon=;",
		"Quote='",
		"Comma=,",
		"Period=.",
		"Slash=/",
		targetOs === "win" ? "IntlBackslash=\\" : "IntlBackslash=<",
	];
}

/** Chrome's default language list per first language (data/chrome-languages.json). */
export const CHROME_LANGUAGES: {
	readonly fallback: string;
	readonly lists: Readonly<Record<string, string[]>>;
} = loadDataFile("data/chrome-languages.json");

/**
 * The language list for a resolved locale: every listed locale, or Chrome's
 * own default list for the primary one (data/chrome-languages.json).
 *
 * The default is the list an off-the-record profile serves whatever the user
 * set, so a Playwright context and a persistent one claim the same list.
 */
export function languagesFor(localeConfig: Config): string[] | null {
	const listed = localeConfig["locale:all"];
	if (pyTruthy(listed)) {
		return String(listed)
			.split(",")
			.map((tag) => tag.trim())
			.filter((tag) => tag);
	}
	const language = localeConfig["locale:language"];
	const region = localeConfig["locale:region"];
	if (!pyTruthy(language)) return null;
	const primary: string = pyTruthy(region) ? `${language}-${region}` : language;
	// language_prefs.cc GetIncognitoLanguageList: a first language the table
	// lacks is followed by the en-US list.
	const known = CHROME_LANGUAGES.lists[primary];
	return known
		? [...known]
		: [primary, ...CHROME_LANGUAGES.lists[CHROME_LANGUAGES.fallback]];
}

/**
 * Merge `prefs` into the profile's Default/Preferences file.
 *
 * Keys are Chromium's dotted pref paths ("credentials_enable_service",
 * "profile.default_content_setting_values.notifications") or nested objects; a
 * dotted key is expanded into the nested form Chromium stores.
 */
export function writeChromiumPrefs(userDataDir: string, prefs: Config): string {
	const file = path.join(userDataDir, "Default", "Preferences");
	let current: Config;
	try {
		current = JSON.parse(fs.readFileSync(file, "utf8"));
	} catch {
		current = {};
	}
	const merge = (target: Config, source: Config): void => {
		for (const [key, value] of Object.entries(source)) {
			if (isPlainObject(value) && isPlainObject(target[key]))
				merge(target[key], value);
			else target[key] = value;
		}
	};
	for (const [key, value] of Object.entries(prefs)) {
		let nested: any = value;
		for (const part of key.split(".").reverse()) nested = { [part]: nested };
		merge(current, nested);
	}
	fs.mkdirSync(path.dirname(file), { recursive: true });
	fs.writeFileSync(file, JSON.stringify(current));
	return file;
}

/*
 * What a set of launch options carries
 */

/** The CAMOU_CONFIG_<n> chunks of a set of launch options, joined in order. */
export function camouConfigBlob(fromOptions: Config): string {
	const env: Record<string, any> = fromOptions.env ?? {};
	return Object.entries(env)
		.filter(([k]) => /^CAMOU_CONFIG_\d+$/.test(k))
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

/** The config a set of launch options carries in its environment. */
export function launchConfig(fromOptions: Config): Config {
	const blob = camouConfigBlob(fromOptions);
	if (!blob) return {};
	try {
		const config = JSON.parse(blob);
		return isPlainObject(config) ? config : {};
	} catch {
		return {};
	}
}

/**
 * The OS ('macos', 'windows' or 'linux') of the identity these launch options
 * claim, the host's when they claim no user agent.
 */
export function launchOs(fromOptions: Config): OsName {
	return OS_NAMES[getTargetOs(launchConfig(fromOptions))] as OsName;
}

export interface GeolocationOption {
	latitude: number;
	longitude: number;
	accuracy?: number;
}

/**
 * Whether these launch options are a passthrough launch's: every drawn
 * identity claims a user agent, and a passthrough launch draws none.
 */
export function launchIsPassthrough(fromOptions: Config): boolean {
	return !("navigator.userAgent" in launchConfig(fromOptions));
}

/**
 * The position these launch options place the browser at, as Playwright's
 * `geolocation` option, or null.
 */
export function launchGeolocation(
	fromOptions: Config,
): GeolocationOption | null {
	return geolocationOf(launchConfig(fromOptions));
}

/**
 * The position an identity places its browser at, as Playwright's
 * `geolocation` option, or null.
 */
export function geolocationOf(config: Config): GeolocationOption | null {
	const latitude = config["geolocation:latitude"];
	const longitude = config["geolocation:longitude"];
	if (
		latitude === null ||
		latitude === undefined ||
		longitude === null ||
		longitude === undefined
	) {
		return null;
	}
	const geolocation: GeolocationOption = { latitude, longitude };
	if (pyTruthy(config["geolocation:accuracy"]))
		geolocation.accuracy = config["geolocation:accuracy"];
	return geolocation;
}

/**
 * The core count the browser must be pinned to for these launch options, or
 * null: the identity's navigator.hardwareConcurrency when this host can honour
 * it (see cpu_affinity), so a page measuring parallelism sees the reported
 * number.
 */
export function pinnedCoreCount(fromOptions: Config): number | null {
	if (!cpuAffinity.supported()) return null;
	const value = launchConfig(fromOptions)["navigator.hardwareConcurrency"];
	// The host's count, not this process's live mask: a concurrent pinned
	// launch narrows that while its browser spawns.
	const cores = cpuAffinity.hostCoreCount();
	if (
		typeof value === "number" &&
		Number.isInteger(value) &&
		cores &&
		value >= 1 &&
		value < cores
	) {
		return value;
	}
	return null;
}

/*
 * Context defaults
 */

/**
 * Playwright context options that would make one context's pages a different
 * machine from its workers and request headers, which answer from the
 * context's identity whatever Playwright emulates in a page. Named as Playwright's JS API names
 * them (Python: user_agent, is_mobile, device_scale_factor, screen, has_touch).
 */
export const PER_CONTEXT_IDENTITY_OPTIONS: Readonly<Record<string, string>> = {
	userAgent:
		"navigator.userAgent comes from the identity; NewContext draws a context's own",
	isMobile: "Camouwolf only has desktop identities",
	deviceScaleFactor:
		"it changes the device pixel ratio without the screen the identity claims",
	screen:
		"the screen comes from the launch identity; use the `screen` launch option",
	hasTouch: "the launch identity reports no touchscreen",
};

/**
 * The context options in `options` that would make a context's pages disagree
 * with its identity, each with the reason.
 */
export function perContextIdentityProblems(options: Config): string[] {
	return Object.entries(PER_CONTEXT_IDENTITY_OPTIONS)
		.filter(
			([option]) => options[option] !== null && options[option] !== undefined,
		)
		.map(([option, why]) => `${option}= cannot be set per context: ${why}`);
}

/**
 * Throw IncoherentIdentity for a context option that would make a context's
 * pages disagree with its identity.
 */
export function refusePerContextIdentity(options: Config): void {
	const problems = perContextIdentityProblems(options);
	if (problems.length) {
		throw new IncoherentIdentity(
			`${problems.join("; ")}. Workers and request headers would still answer as the context's ` +
				"identity. NewContext draws a context its own.",
		);
	}
}

/**
 * The adjustment every newPage()/newContext() of a Camouwolf browser gets.
 *
 * - no viewport: Playwright's default 1280x720 viewport is a device-metrics
 *   override, which replaces the window size the identity launched with and
 *   reports the viewport as the screen. Without it the page reads the real
 *   window. A caller's `viewport` wins.
 * - the host's own media features instead of Playwright's emulated ones.
 * - the launch's geolocation (geoip, or geolocation:* in config) as the
 *   position a grant answers with. The permission stays at "prompt", as in
 *   a browser no site has asked yet; a granted one is a tell.
 * - a LeakWarning for an option its pages would answer with against the
 *   context's identity (NewContext refuses those outright), unless the
 *   launch is passthrough.
 *
 * Returns the adjusted copy of the options.
 */
export function contextDefaults(
	geolocation: GeolocationOption | null | undefined,
	passthrough = false,
): (options?: Config) => Config {
	return (options?: Config): Config => {
		const out: Config = { ...options };
		// A passthrough browser has no identity to contradict.
		for (const problem of passthrough ? [] : perContextIdentityProblems(out)) {
			warn(
				loadWarnings().per_context_identity.replaceAll(
					"{problem}",
					() => problem,
				),
				"LeakWarning",
			);
		}
		// Python's no_viewport=True is `viewport: null` in Playwright's JS API.
		if ("noViewport" in out) {
			const noViewport = out.noViewport;
			delete out.noViewport;
			if (noViewport && !("viewport" in out)) out.viewport = null;
		} else if (!("viewport" in out)) {
			out.viewport = null;
		}
		for (const [option, value] of Object.entries(STOCK_MEDIA_DEFAULTS)) {
			if (!(option in out)) out[option] = value;
		}
		if (geolocation && !("geolocation" in out)) {
			out.geolocation = { ...geolocation };
		}
		return out;
	};
}

/**
 * Patch 0031 sends a proxied context's WebRTC through the proxy; this keeps it
 * to TCP there, with no UDP at all.
 */
export const WEBRTC_BLOCK_SWITCH =
	"--force-webrtc-ip-handling-policy=disable_non_proxied_udp";

/**
 * Camoucat's NewContext options that would name another browser build than the
 * one running, which every context shares.
 */
export const OTHER_BUILD_OPTIONS: readonly string[] = [
	"preset",
	"ff_version",
	"chrome_version",
];

/**
 * Whether this host has a public IPv6 address that geolocates where the IPv4
 * identity does. Warns when it has one that does not.
 */
export async function keepsIpv6(
	geoConfig: Config,
	geoipDb: string | undefined,
	iKnowWhatImDoing: boolean | undefined,
): Promise<boolean> {
	const ipv6 = await utilsDeps.publicIpv6();
	if (ipv6 === null) return false;
	let ipv6Config: Config = {};
	try {
		ipv6Config = (await utilsDeps.getGeolocation(ipv6, geoipDb)).asConfig();
	} catch (error) {
		if (!(error instanceof UnknownIPLocation)) throw error;
	}
	if (
		["timezone", "locale:region"].every(
			(key) => ipv6Config[key] === geoConfig[key],
		)
	)
		return true;
	LeakWarning.warn(loadWarnings().ipv6_elsewhere, iKnowWhatImDoing);
	return false;
}

/**
 * Throw for a NewContext option a context cannot take: NotImplementedError for
 * a Camoucat one naming another browser build than the one every context runs
 * in, IncoherentIdentity for one its pages would contradict.
 */
export function refuseContextOptions(contextOptions: Config): void {
	for (const option of OTHER_BUILD_OPTIONS) {
		if (
			contextOptions[option] !== null &&
			contextOptions[option] !== undefined
		) {
			throw new NotImplementedError(
				`NewContext(${option}=) is not implemented in Camouwolf: a context runs in the ` +
					"browser's own Chromium build. Launch another browser for another build.",
			);
		}
	}
	refusePerContextIdentity(contextOptions);
}

/** The language list these launch options give the browser. */
export function launchLanguages(fromOptions: Config): string[] | null {
	for (const arg of fromOptions.args ?? []) {
		if (String(arg).startsWith("--accept-lang=")) {
			return String(arg).split("=").slice(1).join("=").split(",");
		}
	}
	return null;
}

/**
 * The Chromium version the launch's identity claims: the binary's, or the
 * chrome_version milestone the launch was given.
 */
export function launchFullVersion(fromOptions: Config): string {
	const fullVersion = resolveVersion(fromOptions.executablePath);
	const claimed = /Chrome\/(\d+)/.exec(
		String(launchConfig(fromOptions)["navigator.userAgent"] ?? ""),
	);
	if (
		claimed &&
		Number(claimed[1]) !== Number.parseInt(fullVersion.split(".", 1)[0], 10)
	) {
		return `${Number(claimed[1])}.0.0.0`;
	}
	return fullVersion;
}

/** What NewContext draws a context's identity from. */
export interface ContextIdentityOptions {
	proxy?: ProxyConfig | null;
	os?: string | null;
	fingerprint?: Record<string, any> | null;
	config?: Config | null;
	webgl_config?: [string, string] | null;
	webrtc_ip?: string | null;
	fonts?: string[] | null;
	custom_fonts_only?: boolean | null;
	locale?: string | string[] | null;
	timezoneId?: string | null;
	i_know_what_im_doing?: boolean | null;
}

/**
 * Keys of the browser rather than of a machine, which a context keeps from the
 * launch: its renderers read the context's config in place of the launch's.
 */
export const BROWSER_KEYS = [
	"network:ipv4Only",
	"allowAddonNewtab",
	"instantAnimations",
	"showcursor",
] as const;

/**
 * A context's own identity and language list, drawn for the browser that
 * `fromOptions` launched.
 *
 * The machine is drawn afresh on the launch's OS, screen, window and core
 * count, which one browser process cannot vary. A proxied context is placed
 * where the proxy exits, looked up through it; any other leaves from the
 * browser's address and so keeps the launch's place and languages.
 */
export async function contextIdentity(
	fromOptions: Config,
	{
		proxy,
		os,
		fingerprint,
		config: callerConfig,
		webgl_config,
		webrtc_ip,
		fonts,
		custom_fonts_only,
		locale,
		timezoneId,
		i_know_what_im_doing,
	}: ContextIdentityOptions = {},
): Promise<{ identity: Config; languages: string[] }> {
	const launch = launchConfig(fromOptions);
	if (!Object.keys(launch).length) {
		throw new ValueError(
			"NewContext needs a browser launched by Camouwolf: a context identity is drawn to fit it",
		);
	}
	if (launchIsPassthrough(fromOptions)) {
		throw new ValueError(
			"NewContext draws a context its own identity, and a passthrough browser injects none. " +
				"Use browser.newContext(), whose pages are this machine as the rest of the browser is.",
		);
	}
	const targetOs = launchOs(fromOptions);
	if (os !== undefined && os !== null && os !== targetOs) {
		throw new ValueError(
			`NewContext(os='${os}'): the browser launched as '${targetOs}', and its contexts share the ` +
				"fonts and maths library it launched with. Launch another browser for another OS.",
		);
	}
	const config: Config = { ...(callerConfig ?? {}) };
	if (!i_know_what_im_doing) warnManualConfig(config);
	if (timezoneId) config.timezone = timezoneId;
	if (webrtc_ip) {
		config[validIPv4(webrtc_ip) ? "webrtc:ipv4" : "webrtc:ipv6"] = webrtc_ip;
	}
	let contextLocale = locale;
	if (!proxy) {
		for (const [key, value] of Object.entries(launch)) {
			if (
				key === "timezone" ||
				key.startsWith("geolocation:") ||
				key.startsWith("webrtc:")
			) {
				setDefault(config, key, value);
			}
		}
		contextLocale = pyTruthy(locale) ? locale : launchLanguages(fromOptions);
	}
	const canvasNoise = "canvas:farblingToken" in launch;
	// A context renders as its browser does: natively where the launch claims no
	// GPU, and beside an unfarbled canvas as the GPU the launch claims.
	const launchGpu: [string, string] = [
		launch["webGl:vendor"],
		launch["webGl:renderer"],
	];
	// A Pro browser draws every context on the GPU its lease names.
	const leased = Boolean(fromOptions.env?.[RENDER_FILE_ENV]);
	if (
		(leased || !canvasNoise) &&
		!pyTruthy(webgl_config) &&
		(fingerprint === undefined || fingerprint === null) &&
		utilsDeps
			.chromeGpus(targetOs)
			.some(([v, r]) => v === launchGpu[0] && r === launchGpu[1])
	) {
		webgl_config = launchGpu;
	}
	const { languages } = await drawIdentity(config, {
		os: targetOs,
		webgl_config,
		geoip: Boolean(proxy),
		proxy,
		block_webrtc: (fromOptions.args ?? []).includes(WEBRTC_BLOCK_SWITCH),
		locale: contextLocale,
		fingerprint,
		screen: null,
		fonts,
		custom_fonts_only,
		fullVersion: launchFullVersion(fromOptions),
		i_know_what_im_doing: Boolean(i_know_what_im_doing),
		browserBinary: fromOptions.executablePath,
		launch,
		canvas_noise: canvasNoise,
		rendering: launchGpu.every(Boolean) ? "spoofed" : null,
	});
	if (
		leased &&
		(config["webGl:vendor"] !== launchGpu[0] ||
			config["webGl:renderer"] !== launchGpu[1])
	) {
		throw new ValueError(
			`NewContext: this browser draws every context on its lease's GPU, ${launchGpu[1]}, and this ` +
				`identity claims ${config["webGl:renderer"]}. Launch another browser for another GPU.`,
		);
	}
	for (const key of BROWSER_KEYS) {
		if (key in launch) config[key] = launch[key];
	}
	// The browser serves navigator.languages from the context's language pref.
	delete config["navigator.languages"];
	if (!languages?.length) {
		throw new ValueError(
			"NewContext needs a locale: neither it nor the launch names one",
		);
	}
	return { identity: config, languages };
}

/**
 * The newContext() options NewContext passes for a context with `identity`:
 * the caller's, placed where the identity is.
 */
export function newContextOptions(
	contextOptions: Config,
	identity: Config,
	proxy?: ProxyConfig | null,
	geolocation?: GeolocationOption | null,
): Config {
	let storageState = contextOptions.storageState;
	if (typeof storageState === "string") {
		storageState = JSON.parse(fs.readFileSync(storageState, "utf8"));
	}
	if (storageState?.origins?.length) {
		// Playwright writes them from a page, and a context takes its identity
		// before its first renderer.
		throw new ValueError(
			"NewContext(storageState) with origins' localStorage is not supported: set it from a " +
				"page of the new context instead. Cookies alone are.",
		);
	}
	const options: Config = { ...contextOptions };
	if (proxy) options.proxy = proxy;
	// A position the caller gives is granted with it; the identity's own
	// (geoip's) is not, as a browser no site has asked yet has none granted.
	if (geolocation) {
		const permissions: string[] = [...(options.permissions ?? [])];
		if (!permissions.includes("geolocation")) permissions.push("geolocation");
		options.permissions = permissions;
	}
	const place = geolocation ?? geolocationOf(identity);
	if (place) options.geolocation = place;
	return options;
}

/** Target.setBrowserContextIdentity's parameters (patch 0034). */
export function setContextIdentityParams(
	contextId: string,
	identity: Config,
	languages: string[],
): Config {
	return {
		browserContextId: contextId,
		identity: configJson(identity),
		languages,
	};
}

/**
 * The one browser context Target.getBrowserContexts lists in `after` and not
 * in `before`.
 */
export function createdContextId(before: Config, after: Config): string {
	const known = new Set<string>(before.browserContextIds);
	const created = (after.browserContextIds as string[]).filter(
		(id) => !known.has(id),
	);
	if (created.length !== 1) {
		throw new Error(
			`Expected one new browser context, found ${created.length}: was another made at the same time?`,
		);
	}
	return created[0];
}

/**
 * Launch options for launchPersistentContext(). The launch itself creates the
 * context, so the defaults newContext() would get go into the options.
 */
export function persistentContextOptions(fromOptions: Config): Config {
	return contextDefaults(
		launchGeolocation(fromOptions),
		launchIsPassthrough(fromOptions),
	)(fromOptions);
}

/**
 * Warn that a non-persistent launch carries extensions its contexts will not
 * run.
 */
export function warnAddonsWithoutProfile(fromOptions: Config): void {
	const args: unknown[] = fromOptions.args ?? [];
	if (args.some((arg) => String(arg).startsWith("--load-extension="))) {
		warn(loadWarnings().addons_need_persistent_context, "RuntimeWarning");
	}
}

const LAUNCH_OPTIONS = Symbol("camouwolfLaunchOptions");

/**
 * Give every newPage()/newContext() of `browser` Camouwolf's defaults, and keep
 * the launch options NewContext draws a context's identity to fit.
 */
export function attachContextDefaults<T>(browser: T, fromOptions: Config): T {
	(browser as any)[LAUNCH_OPTIONS] = fromOptions;
	const adjust = contextDefaults(
		launchGeolocation(fromOptions),
		launchIsPassthrough(fromOptions),
	);
	for (const name of ["newPage", "newContext"] as const) {
		const original = (browser as any)[name];
		if (typeof original !== "function") continue;
		(browser as any)[name] = (options?: Config, ...rest: any[]) =>
			original.call(browser, adjust(options), ...rest);
	}
	attachDriverDefaults(browser);
	return browser;
}

/*
 * Defaults and telemetry
 */

/**
 * `options` with each one the caller left unset taken from the defaults file,
 * overlaid with the user's own.
 */
export function launchDefaults<T extends Record<string, unknown>>(
	options: T,
): T {
	return applyDefaults(loadDefaults(PRODUCT, DEFAULTS_FILE), options);
}

const TELEMETRY_ENV = "CAMOUWOLF_TELEMETRY";

/**
 * Count anti-bot outcomes on every context of `target` (a Browser, or a
 * persistent BrowserContext) when telemetry is on; see camoucore's telemetry
 * for what is sent. Telemetry never fails a launch.
 */
export function startTelemetry(
	target: any,
	fromOptions: Config,
	setting: boolean | null | undefined,
	persistent: boolean,
): void {
	try {
		if (
			!telemetryEnabled(PRODUCT, setting) ||
			fromOptions.env?.[TELEMETRY_ENV] === "0"
		)
			return;
		const passthrough = launchIsPassthrough(fromOptions);
		const telemetry = new Telemetry(PRODUCT, {
			version: LIBRARY_VERSION,
			browserVersion: resolveVersion(fromOptions.executablePath),
			crossOs:
				!passthrough && launchOs(fromOptions) !== OS_NAMES[utilsDeps.osName()],
			passthrough,
			proxy: fromOptions.proxy ?? null,
		});
		const watch = (context: any) => {
			try {
				telemetry.watch(context);
			} catch {
				// Telemetry never affects a launch.
			}
		};
		if (persistent) {
			watch(target);
			target.on("close", () => void telemetry.close());
			return;
		}
		for (const name of ["newPage", "newContext"] as const) {
			const original = target[name];
			if (typeof original !== "function") continue;
			target[name] = async (...args: any[]) => {
				const made = await original.apply(target, args);
				watch(name === "newPage" ? made.context() : made);
				return made;
			};
		}
		telemetry.watchBrowser(target);
	} catch {
		// Telemetry never affects a launch.
	}
}

/**
 * Headless Chrome's --screen-info for the identity's screen, or null without
 * one. Its own screen is 800x600, which its window manager fills on fullscreen
 * and maximize; the page reads the identity's (patch 0004). Sizes and
 * work-area insets are in device pixels.
 */
export function headlessScreenInfo(config: Config): string | null {
	const width = num(config["screen.width"] || 0);
	const height = num(config["screen.height"] || 0);
	if (!width || !height) return null;
	const dpr = num(config["window.devicePixelRatio"] || 1);
	const left = num(config["screen.availLeft"] || 0);
	const top = num(config["screen.availTop"] || 0);
	const insets: [string, number][] = [
		["workAreaLeft", left],
		["workAreaTop", top],
		[
			"workAreaRight",
			width - left - num(config["screen.availWidth"] || width - left),
		],
		[
			"workAreaBottom",
			height - top - num(config["screen.availHeight"] || height - top),
		],
	];
	// Chrome rounds a window's DIP size up from pixels, so the screen's pixels
	// are rounded down for a fullscreen window to measure the identity's screen.
	const parts = [
		`${Math.floor(width * dpr + 1e-6)}x${Math.floor(height * dpr + 1e-6)}`,
		`devicePixelRatio=${dpr}`,
		`colorDepth=${num(config["screen.colorDepth"] || 24)}`,
		...insets
			.filter(([, value]) => value)
			.map(([name, value]) => `${name}=${Math.floor(value * dpr + 0.5)}`),
	];
	return `--screen-info={${parts.join(" ")}}`;
}

/** The launch options a Camouwolf browser was launched with. */
export function launchOptionsOf(browser: unknown): Config {
	const fromOptions = (browser as any)?.[LAUNCH_OPTIONS];
	if (!fromOptions) {
		throw new ValueError(
			"NewContext needs a browser from NewBrowser or Camouwolf: a context identity is drawn to fit it",
		);
	}
	return fromOptions;
}

/*
 * Virtual displays
 */

/**
 * Start the display headless="virtual" or "virtual-gpu" asks for.
 *
 * Takes the display's own options out of `options` and points the launch at
 * the display. Returns the display, or null, and the headless value to launch
 * with.
 */
export async function startVirtualDisplay(
	headless: Headless | undefined | null,
	debug: boolean | undefined | null,
	options: LaunchOptions & GpuDisplayOptions,
): Promise<[VirtualDisplay | null, boolean | undefined | null]> {
	const { gpu, require_gpu } = options;
	delete options.gpu;
	delete options.require_gpu;
	let display: VirtualDisplay;
	if (headless === "virtual-gpu") {
		display = new GpuDisplay(
			utilsDeps.selectGpu(gpu),
			Boolean(debug),
			require_gpu !== false,
		);
		// The caller's own switches come after, and win.
		options.args = [...GPU_SWITCHES, ...(options.args ?? [])];
	} else if (
		(gpu !== undefined && gpu !== null) ||
		(require_gpu !== undefined && require_gpu !== null)
	) {
		throw new ValueError(
			"gpu and require_gpu apply to headless='virtual-gpu' only",
		);
	} else if (headless === "virtual") {
		display = new VirtualDisplay(PRODUCT, Boolean(debug));
	} else {
		return [null, headless as boolean | undefined | null];
	}
	// launchOptions sizes the display to the identity and starts it.
	options.virtual_display = display;
	return [display, false];
}

/*
 * The launch
 */

/** A bound on the screen a generated fingerprint may claim. */
export type ScreenConstraint =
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

/** repr() of a list of (vendor, renderer) tuples. */
function reprPairs(pairs: ReadonlyArray<readonly [string, string]>): string {
	return `[${pairs.map(([v, r]) => `(${pyStrRepr(v)}, ${pyStrRepr(r)})`).join(", ")}]`;
}

/** An fpgen condition on navigator.languages: the first is `language`'s. */
/** A Camoucat-format preset's OS, GPU and recorded config values. */
export interface PresetIdentity {
	os: OsName;
	webglConfig: [string, string];
	config: Config;
}

// A preset's fields and the config keys they set; the rest of the identity is
// drawn from an fpgen record of a machine with the preset's GPU.
const PRESET_KEYS: Readonly<Record<string, Readonly<Record<string, string>>>> =
	{
		navigator: {
			hardwareConcurrency: "navigator.hardwareConcurrency",
			maxTouchPoints: "navigator.maxTouchPoints",
		},
		screen: {
			width: "screen.width",
			height: "screen.height",
			colorDepth: "screen.colorDepth",
			availWidth: "screen.availWidth",
			availHeight: "screen.availHeight",
			devicePixelRatio: "window.devicePixelRatio",
		},
	};

/**
 * The OS, GPU and recorded values of a Camoucat-format preset recorded from
 * Chrome. Its user agent names only the OS: the version is the binary's.
 */
export function presetIdentity(preset: unknown): PresetIdentity {
	if (!isPlainObject(preset)) {
		throw new ValueError(
			`fingerprint_preset must be a dict, not ${pyTypeName(preset)}`,
		);
	}
	const userAgent = pyStr(preset.navigator?.userAgent || "");
	if (!userAgent.includes("Chrome/") || userAgent.includes("Firefox/")) {
		throw new NonChromeFingerprint(
			`fingerprint_preset was not recorded from Chrome (its user agent is ${pyRepr(userAgent)}); ` +
				"a Firefox preset describes a browser Camouwolf is not",
		);
	}
	const targetOs = clienthints.uaOs(userAgent);
	if (targetOs === null) {
		throw new ValueError(
			`fingerprint_preset user agent ${pyRepr(userAgent)} names no desktop OS`,
		);
	}
	const webgl = preset.webgl || {};
	if (!(webgl.unmaskedVendor && webgl.unmaskedRenderer)) {
		throw new ValueError(
			"fingerprint_preset needs webgl.unmaskedVendor and webgl.unmaskedRenderer",
		);
	}
	const config: Config = {};
	for (const [section, fields] of Object.entries(PRESET_KEYS)) {
		for (const [field, key] of Object.entries(fields)) {
			const value = preset[section]?.[field];
			if (value !== undefined && value !== null) config[key] = value;
		}
	}
	if (pyTruthy(preset.timezone)) config.timezone = preset.timezone;
	return {
		os: OS_NAMES[targetOs] as OsName,
		webglConfig: [webgl.unmaskedVendor, webgl.unmaskedRenderer],
		config,
	};
}

/** The OSes in `os` that have `cpu`; ValueError when none does. */
export function osesForCpu(cpu: unknown, os: ListOrString): ListOrString {
	const names = typeof os === "string" ? [os] : [...os];
	const fits: string[] = [];
	const errors: string[] = [];
	for (const name of names) {
		try {
			coherence.resolveCpu(cpu, OS_KEYS[name] ?? (name as TargetOS));
			fits.push(name);
		} catch (err) {
			if (!(err instanceof ValueError)) throw err;
			errors.push(err.message);
		}
	}
	if (!fits.length) {
		throw new ValueError(`cpu=${pyRepr(cpu)}: ${errors.join("; ")}`);
	}
	return typeof os === "string" ? os : fits;
}

/** A proxy server without a scheme is an HTTP proxy, to Playwright and Chromium. */
export const PROXY_DEFAULT_PORTS: Record<string, number> = {
	socks5: 1080,
	http: 80,
	https: 443,
};

/** The config key the browser reads a proxy's credentials from, by scheme. */
export const PROXY_CREDENTIAL_KEYS: Record<string, string> = {
	socks5: "proxy:socks5Credentials",
	http: "proxy:httpCredentials",
	https: "proxy:httpCredentials",
};

/**
 * The "host:port" the browser looks a proxy's credentials up by: the proxy's
 * canonical host and port, as net::HostPortPair prints them.
 */
export function proxyKey(server: string): string {
	const { schema, url, port } = ProxyHelper.parseServer(server);
	let host = url.replace(/^\[|\]$/g, "").toLowerCase();
	// The URL parser writes an IPv6 address in its one canonical form.
	if (host.includes(":")) host = new URL(`http://[${host}]`).hostname;
	return `${host}:${port || PROXY_DEFAULT_PORTS[(schema || "http").toLowerCase()]}`;
}

/**
 * The first browser interface that reads proxy:httpCredentials. An older build
 * ignores the key, so its HTTP proxy's challenge is left to Playwright.
 */
export const HTTP_PROXY_CREDENTIALS_INTERFACE = 3;

/**
 * A proxy without its credentials, for Playwright, and the config that gives
 * them to the browser instead. Playwright refuses SOCKS5 credentials for
 * Chromium, and answers an HTTP proxy's challenge by intercepting every
 * request, which turns the cache off; a browser of `browserInterface` 3 or
 * newer answers it itself.
 */
export function splitProxyCredentials(
	proxy: ProxyConfig | null | undefined,
	browserInterface: number,
): [ProxyConfig | null | undefined, Config] {
	if (!proxy?.username) return [proxy, {}];
	const scheme = (
		ProxyHelper.parseServer(proxy.server).schema || "http"
	).toLowerCase();
	const key = PROXY_CREDENTIAL_KEYS[scheme];
	if (!key) return [proxy, {}];
	if (
		scheme !== "socks5" &&
		browserInterface < HTTP_PROXY_CREDENTIALS_INTERFACE
	) {
		return [proxy, {}];
	}
	const username = proxy.username;
	const password = proxy.password || "";
	if (scheme === "socks5") {
		for (const [field, value] of [
			["username", username],
			["password", password],
		]) {
			const bytes = Buffer.byteLength(value, "utf-8");
			if (bytes < 1 || bytes > 255) {
				throw new ValueError(`A SOCKS5 ${field} is 1 to 255 bytes (RFC 1929)`);
			}
		}
	}
	const { username: _u, password: _p, ...stripped } = proxy;
	return [
		stripped,
		{ [key]: { [proxyKey(proxy.server)]: { username, password } } },
	];
}

/** The config with proxy credentials masked, for printing. */
export function maskedConfig(config: Config): Config {
	const masked = { ...config };
	for (const key of new Set(Object.values(PROXY_CREDENTIAL_KEYS))) {
		if (!pyTruthy(config[key])) continue;
		masked[key] = Object.fromEntries(
			Object.entries(config[key] as Config).map(([proxy, entry]) => [
				proxy,
				{ username: entry.username, password: "***" },
			]),
		);
	}
	return masked;
}

const PEM_CERTIFICATE =
	/-----BEGIN CERTIFICATE-----([\s\S]*?)-----END CERTIFICATE-----/g;

/**
 * Move certificatePaths into certificates: each file's certificates, PEM or
 * DER, as the base64 DER the browser trusts.
 */
export function readCertificatePaths(config: Config): void {
	const paths: string[] = config.certificatePaths || [];
	delete config.certificatePaths;
	const certificates: string[] = (config.certificates || []).map((c: string) =>
		c.replace(PEM_CERTIFICATE, "$1"),
	);
	for (const file of paths) {
		const data = fs.readFileSync(file);
		const bodies = [...data.toString("latin1").matchAll(PEM_CERTIFICATE)].map(
			(m) => m[1],
		);
		certificates.push(...(bodies.length ? bodies : [data.toString("base64")]));
	}
	if (certificates.length) {
		config.certificates = certificates.map((c) => c.replace(/\s+/g, ""));
	}
}

export function speaks(language: string): (value: unknown) => boolean {
	const wanted = language.split("-")[0].toLowerCase();
	return (value) =>
		Array.isArray(value) &&
		value.length > 0 &&
		pyStr(value[0]).split("-")[0].toLowerCase() === wanted;
}

/** Whether `err` is fpgen finding no recorded machine that fits the constraints. */
function noRecordedMachine(err: unknown): boolean {
	return (
		err instanceof ValueError ||
		err instanceof FpgenValueError ||
		err instanceof InvalidConstraints ||
		// A ValueError in Python, where `except ValueError` takes it.
		err instanceof RestrictiveConstraints ||
		err instanceof RuntimeError
	);
}

/**
 * Draw an fpgen Chrome fingerprint whose GPU the identity may claim.
 *
 * Without `webglConfig`, any recorded hardware GPU on a backend its OS uses, and
 * with `served` one of those renderers.
 * With it, a record of exactly that device: its limits, screen and fonts are
 * then the ones a machine with that GPU reported.
 *
 * With `language`, a record of Chrome in that language where fpgen has one:
 * a machine's voices and fonts follow the language its OS was installed in.
 *
 * `cores` maps a record's hardwareConcurrency to the count the launch will
 * report (the host's, unless pinned). A Mac's GPU is checked against that
 * count, not the record's: an Apple Silicon GPU on a 4-core host would claim
 * a Mac no one makes. `fixedCores` is that count when no record changes it
 * (the host's, unpinned); fpgen then samples only Mac GPUs that fit it.
 */
export async function drawFingerprint(
	os: ListOrString | null | undefined,
	screen: Screen | null | undefined,
	window: readonly [number, number] | null | undefined,
	webglConfig: readonly [string, string] | null | undefined,
	language?: string,
	cpu?: Record<string, string> | null,
	cores?: ((drawn: unknown) => number | null) | null,
	fixedCores?: number | null,
	served?: ReadonlySet<string> | null,
): Promise<Config> {
	await utilsDeps.ensureModel();
	const names: string[] = typeof os === "string" ? [os] : [...(os ?? [])];
	let gpu: (value: unknown) => boolean;
	if (webglConfig?.length) {
		const [vendor, renderer] = webglConfig;
		const has = (name: string) =>
			utilsDeps
				.chromeGpus(name)
				.some(([v, r]) => v === vendor && r === renderer);
		if (!names.some(has)) {
			const possible = names
				.flatMap((name) => utilsDeps.chromeGpus(name))
				.sort((a, b) => comparePyStr(a[0], b[0]) || comparePyStr(a[1], b[1]));
			throw new ValueError(
				`No recorded Chrome device with vendor ${pyRepr(vendor)} and renderer ${pyRepr(renderer)} on ` +
					`${names.join(", ")}. Possible pairs: ${reprPairs(possible)}`,
			);
		}
		// fpgen hands a predicate the recorded value lowercased.
		const wantedVendor = vendor.toLowerCase();
		const wantedRenderer = renderer.toLowerCase();
		gpu = (value) =>
			isPlainObject(value) &&
			pyStr(value.vendor ?? null).toLowerCase() === wantedVendor &&
			pyStr(value.renderer ?? null).toLowerCase() === wantedRenderer;
	} else if (served) {
		// fpgen hands a predicate the recorded value lowercased.
		const renderers = new Set([...served].map((name) => name.toLowerCase()));
		gpu = (value) =>
			usableGpu(value) &&
			renderers.has(pyStr((value as Config).renderer ?? null).toLowerCase());
	} else {
		gpu = (value) => usableGpu(value);
	}
	if (cpu !== undefined && cpu !== null) {
		const claims = names.map(
			(name) =>
				[OS_KEYS[name], coherence.resolveCpu(cpu, OS_KEYS[name])] as const,
		);
		if (webglConfig?.length) {
			const misfits = claims.map(([osKey, claim]) =>
				coherence.cpuMisfit(webglConfig[1], null, osKey, ...claim),
			);
			if (misfits.every(Boolean)) {
				throw new ValueError(
					`cpu=${pyRepr(cpu)}: no machine has ${misfits[0]}`,
				);
			}
		}
		const anyGpu = gpu;
		gpu = (value) =>
			anyGpu(value) &&
			claims.some(
				([osKey, claim]) =>
					!coherence.cpuMisfit(
						isPlainObject(value) ? value.renderer : null,
						null,
						osKey,
						...claim,
					),
			);
	}

	if (
		fixedCores !== undefined &&
		fixedCores !== null &&
		(!names.length || names.some((name) => (OS_KEYS[name] ?? name) === "mac"))
	) {
		// fpgen hands a predicate the recorded value lowercased.
		const misfits = new Set(
			utilsDeps
				.chromeGpus("mac")
				.filter(([, renderer]) =>
					coherence.machineMisfit(renderer, "mac", fixedCores, null, null),
				)
				.map(([, renderer]) => renderer.toLowerCase()),
		);
		if (misfits.size) {
			const fittingGpu = gpu;
			gpu = (value) =>
				fittingGpu(value) &&
				!misfits.has(
					pyStr(
						isPlainObject(value) ? (value.renderer ?? null) : null,
					).toLowerCase(),
				);
			if (
				cpu !== undefined &&
				cpu !== null &&
				names.length &&
				!names.some((name) =>
					utilsDeps.chromeGpus(name).some(([vendor, renderer]) =>
						gpu({
							vendor: vendor.toLowerCase(),
							renderer: renderer.toLowerCase(),
						}),
					),
				)
			) {
				throw new ValueError(
					`cpu=${pyRepr(cpu)}: no Mac with that CPU reports hardwareConcurrency ${fixedCores}, the core ` +
						"count this launch reports (the host's, unless pin_cpu_cores keeps a drawn one)",
				);
			}
		}
	}

	const conditions: Record<string, unknown> = { gpu };
	if (language) conditions.languages = speaks(language);
	for (let i = 0; i < MAX_FINGERPRINT_DRAWS; i++) {
		let fingerprint: Config;
		try {
			fingerprint = utilsDeps.generateFingerprint({
				window,
				screen,
				os: pyTruthy(os) ? os : null,
				...conditions,
			});
		} catch (err) {
			if (!("languages" in conditions)) throw err;
			// fpgen has no record of Chrome in this language on these machines
			// (its sampler throws a TypeError on a pairing it never recorded).
			// The draw is then a machine installed in another language.
			delete conditions.languages;
			continue;
		}
		const drawnOs = fingerprintOs(fingerprint);
		// Camouwolf builds are x86-64 desktops. fpgen also records Chrome on ARM
		// Linux ("Linux armv81", "Linux aarch64"), whose platform a build that
		// computes as x86-64 cannot back up.
		const navigator = pyTruthy(fingerprint.navigator)
			? fingerprint.navigator
			: {};
		const platform = navigator.platform ?? null;
		const expected = drawnOs ? clienthints.NAV_PLATFORM[drawnOs] : null;
		if (platform !== expected) continue;
		if (!usableGpu(fingerprint.gpu, drawnOs)) continue;
		if (!readoutNames(fingerprint, fingerprint.gpu.renderer)) continue;
		const drawnScreen = pyTruthy(fingerprint.screen) ? fingerprint.screen : {};
		const recordedCores = navigator.hardwareConcurrency;
		const reported = cores ? cores(recordedCores) : null;
		const claimedCores =
			reported === null || reported === undefined ? recordedCores : reported;
		if (
			coherence.machineMisfit(
				fingerprint.gpu.renderer,
				drawnOs ?? "",
				claimedCores,
				drawnScreen.width,
				drawnScreen.height,
			)
		)
			continue;
		if (
			cpu !== undefined &&
			cpu !== null &&
			coherence.cpuMisfit(
				fingerprint.gpu.renderer,
				claimedCores,
				drawnOs ?? "",
				...coherence.resolveCpu(cpu, drawnOs as TargetOS),
			)
		)
			continue;
		return fingerprint;
	}
	throw new RuntimeError(
		`fpgen drew no desktop Chrome fingerprint with a usable GPU for os=${pyRepr(os ?? null)} in ` +
			`${MAX_FINGERPRINT_DRAWS} draws`,
	);
}

export interface LaunchOptions {
	/** Camouwolf properties to use; they win over generated values. An unknown
	 * key throws UnknownProperty (see data/properties.json). */
	config?: Record<string, any>;
	/** Operating system of the identity: "windows", "macos", "linux", or a list
	 * to choose from. Defaults to this machine's own OS; a Pro build claims
	 * Windows, on a Linux machine, and no other. Another OS needs Camouwolf
	 * Pro, which renders it: a standard build throws UnsupportedOSSpoof unless
	 * `i_know_what_im_doing` is true, and takes this machine's OS from a list
	 * that names it. */
	os?: string | string[];
	/** Whether to block all images. */
	block_images?: boolean;
	/** Keep WebRTC to TCP through the proxy, with no UDP. Without it, a
	 * proxied launch's WebRTC is a machine's at the proxy's exit: UDP goes
	 * through a SOCKS5 proxy's relay, and through no other proxy. */
	block_webrtc?: boolean;
	/** Whether to block WebGL. To prevent leaks, only use this for special cases. */
	block_webgl?: boolean;
	/** Ignore Cross-Origin-Opener-Policy headers, so a popup a COOP page opens
	 * keeps its opener. A COOP page is then not crossOriginIsolated, which it
	 * can read, so it warns. */
	disable_coop?: boolean;
	/** Finish every finite CSS and Web Animation at once. A page reads the zero
	 * duration back, so it warns. */
	instant_animations?: boolean;
	/** Show where automation clicks, with DevTools' click visualization: a
	 * ripple at each mouse or pointer press, painted in the overlay a page
	 * cannot read. Screenshots and a watched window show it. */
	show_cursor?: boolean;
	/** Use a specific WebGL vendor/renderer pair. It must be one fpgen has
	 * recorded from Chrome on `os` (chromeGpus); the whole identity is then
	 * drawn from a machine with that GPU. */
	webgl_config?: [string, string];
	/** The CPU the identity claims: {arch: "x86" | "arm", manufacturer}, either
	 * key optional (a manufacturer implies its arch). It is Sec-CH-UA-Arch, and
	 * the GPU is drawn from machines with that CPU. Manufacturers: windows x86
	 * intel or amd, arm qualcomm; macos x86 intel, arm apple; linux x86 intel or
	 * amd. The browser still computes as the host's x86-64 CPU does. */
	cpu?: Record<string, string>;
	/** Calculate longitude, latitude, timezone, country & locale from the IP
	 * address. Pass the target IP, or `true` to find it automatically. */
	geoip?: string | boolean;
	/** Name of the GeoIP database to use (e.g. "GeoIP AIO by daijro"). */
	geoip_db?: string;
	/** Driver-side humanization. Applied by Camouwolf()/NewBrowser(); only
	 * validated here. */
	humanize?: HumanizeSetting;
	/** Locale(s) to use. The first is the browser's UI and Intl locale; all of
	 * them are navigator.languages and the Accept-Language header. One locale
	 * claims Chrome's default list for it ("de-DE" is de-DE, de, en-US, en). A
	 * non-persistent context serves that default for the first of a longer
	 * list, as Chrome does off the record. */
	locale?: string | string[];
	/** Unpacked Chrome extensions (directories holding a manifest.json). */
	addons?: string[];
	/** Font families to report installed, in addition to the identity's own. */
	fonts?: string[];
	/** Report only `fonts` installed, without the identity's own. */
	custom_fonts_only?: boolean;
	/** Default addons to exclude. */
	exclude_addons?: DefaultAddon[];
	/** Constrains the screen dimensions of the generated fingerprint. */
	screen?: ScreenConstraint;
	/** Set a fixed outer window size instead of the fingerprint's. */
	window?: [number, number];
	/** An fpgen Chrome fingerprint to use instead of drawing one. */
	fingerprint?: Record<string, any>;
	/** A device recorded from real Chrome, in Camoucat's preset format
	 * ({navigator: {userAgent, hardwareConcurrency, maxTouchPoints}, screen:
	 * {width, height, colorDepth, availWidth, availHeight, devicePixelRatio},
	 * webgl: {unmaskedVendor, unmaskedRenderer}, timezone}). The rest is drawn
	 * from an fpgen record of a machine with that GPU, and the version is the
	 * binary's. `true` throws ValueError: no Chrome presets are bundled. */
	fingerprint_preset?: boolean | Record<string, any>;
	/** Chromium milestone to claim. Defaults to the browser's own; another one
	 * disagrees with what the binary can do, and warns. */
	chrome_version?: number;
	/** Camoucat's option; throws NotImplementedError naming chrome_version. */
	ff_version?: number;
	/** Whether to run Chromium's own headless mode. Defaults to false. */
	headless?: boolean | null;
	/** Accepted for Camoucat compatibility; nothing to switch on. */
	main_world_eval?: boolean;
	/** Let extensions open tabs and windows of their own (chrome.tabs.create,
	 * chrome.windows.create, an options page). Off by default, so automation
	 * sees only the pages it opened. */
	allow_addon_new_tab?: boolean;
	/** Custom Camouwolf browser executable path. CAMOUWOLF_EXECUTABLE_PATH in
	 * the environment does the same. */
	executable_path?: string;
	/** Select a specific installed browser version ("official/alpha.1", ...). */
	browser?: string;
	/** Chromium preferences, merged into the profile's Preferences file before
	 * launch. Needs a persistent context (`user_data_dir`). */
	chromium_prefs?: Record<string, any>;
	/** Camoucat's option; throws NotImplementedError. */
	firefox_user_prefs?: Record<string, any>;
	/** Proxy to use for the browser. A proxy's username and password go to
	 * the browser, which answers the proxy's challenge itself (RFC 1929 for
	 * socks5://, a 407 for http:// and https://). They travel in the config's
	 * environment variables, never on the command line, and Playwright never
	 * sees them, so it does not intercept requests (and turn the cache off)
	 * to answer the challenge. */
	proxy?: ProxyConfig;
	/** Keep the HTTP cache. On by default: a page sees a missing cache in what it re-fetches. */
	enable_cache?: boolean;
	/** Arguments to pass to the browser. */
	args?: string[];
	/** Environment variables to set. */
	env?: EnvVars;
	/** Silence warnings, and drop conflicting switches instead of refusing them. */
	i_know_what_im_doing?: boolean;
	/** Prints the config being sent to Camouwolf, with proxy credentials
	 * masked, and has the browser log to stderr (--enable-logging=stderr). */
	debug?: boolean | null;
	/**
	 * Virtual display number. Ex: ':99'. Handled by Camouwolf(), which passes
	 * a display not yet started; it is sized to the identity and started here.
	 */
	virtual_display?: string | VirtualDisplay;
	/**
	 * The virtual display's size in device pixels; the identity's screen, at
	 * its devicePixelRatio, is kept within it.
	 */
	virtual_display_size?: [number, number];
	/** Keep the fingerprint's own core count by pinning the browser to that
	 * many cores. Off by default: the host's count is reported. */
	pin_cpu_cores?: boolean;
	/**
	 * Farble canvas readback as Brave does (canvas:farblingToken). Left
	 * unset, it is on, with a warning, only when the identity is on another
	 * OS than this host.
	 */
	canvas_noise?: boolean | null;
	/**
	 * What draws WebGL, WebGPU and canvas, and which GPU a page is told of.
	 * "host": this machine's own GPU, or software rendering where it has none,
	 * under its real name. Needs an identity on this host's OS. "spoofed":
	 * rendered the same way, but named as a GPU recorded from another machine; a
	 * page that tests that GPU's limits or speed can tell. "pro": a real GPU in
	 * the render farm, settled before the browser starts; the one rendering a
	 * Camouwolf Pro build has, and its default. A standard build throws
	 * ProNotAvailable. Unset on one, it is "host" for an identity on this
	 * host's OS that names no GPU or CPU, else "spoofed".
	 */
	rendering?: Rendering | null;
	/** Launch with this machine's own fingerprint: no identity is drawn and no
	 * identity config, font set, timezone, window size or language is sent.
	 * Behaviour options still apply. An identity option (os, locale, geoip,
	 * config, ...) alongside it throws. */
	passthrough?: boolean;
	/** Report anonymous anti-bot outcome counts per proxy provider (see the
	 * README). Applied by Camouwolf()/NewBrowser(); CAMOUWOLF_TELEMETRY=0 or
	 * DO_NOT_TRACK=1 turns it off too. */
	telemetry?: boolean;
	/** Additional Playwright Chromium launch options. */
	[key: string]: any;
}

/**
 * The keys a context's identity takes from the launch's. The window is one
 * window and its pixel ratio the display's, whichever context draws in it.
 */
function isLaunchGeometry(key: string): boolean {
	return key.startsWith("screen.") || key.startsWith("window.");
}

/** What drawIdentity draws an identity from. */
export interface DrawIdentityOptions {
	os?: ListOrString | null;
	webgl_config?: [string, string] | null;
	geoip?: string | boolean | null;
	geoip_db?: string;
	proxy?: ProxyConfig | null;
	block_webrtc?: boolean | null;
	locale?: string | string[] | null;
	fingerprint?: Record<string, any> | null;
	screen?: Screen | null;
	window?: [number, number];
	fonts?: string[] | null;
	custom_fonts_only?: boolean | null;
	pin_cpu_cores?: boolean | null;
	fullVersion: string;
	i_know_what_im_doing?: boolean;
	browserBinary: string;
	displayBound?: Screen | null;
	virtualDisplay?: boolean;
	/** The browser's own config: given, this is a context's identity. */
	launch?: Config;
	cpu?: Record<string, string> | null;
	/** A preset's values: they stand as a caller's would, except the core count. */
	recorded?: Config | null;
	/** Farble the canvas; null decides by whether the canvas is the host's. */
	canvas_noise?: boolean | null;
	rendering?: Rendering | null;
	/** The renderers a drawn GPU may have (servedGpus); null for any. */
	served?: ReadonlySet<string> | null;
}

/** What draws WebGL, WebGPU and canvas (LaunchOptions.rendering). */
export type Rendering = "host" | "spoofed" | "pro";

/**
 * A whole identity, drawn into `config`: its language list and its OS.
 *
 * `config` holds the caller's keys, which win over drawn ones. With `launch`
 * (the browser's own config) it is a context's identity: the screen, window
 * and core count are the launch's, which one browser process cannot vary.
 *
 * The canvas is farbled when `canvas_noise` says so or, left null, when the
 * identity is on another OS than this host.
 *
 * `rendering` is launchOptions'. An identity on the host's OS whose hardware
 * the caller left open claims no GPU: the browser reports the one it renders
 * on, which its pixels, limits and speed match by construction. "spoofed"
 * claims a recorded GPU there too. `served` holds the renderers a drawn GPU
 * may have.
 */
export async function drawIdentity(
	config: Config,
	{
		os: osOption,
		webgl_config,
		geoip,
		geoip_db,
		proxy,
		block_webrtc,
		locale,
		fingerprint,
		screen,
		window,
		fonts,
		custom_fonts_only,
		pin_cpu_cores,
		fullVersion,
		i_know_what_im_doing,
		browserBinary,
		displayBound = null,
		virtualDisplay = false,
		launch,
		cpu,
		recorded,
		canvas_noise,
		rendering,
		served,
	}: DrawIdentityOptions,
): Promise<{ languages: string[] | null; targetOs: clienthints.OsKey }> {
	const callerKeys = new Set(Object.keys(config));
	let userSetScreenWindow = isDomainSet(config, "screen.", "window.");
	const milestone = Number.parseInt(fullVersion.split(".", 1)[0], 10);

	// ---- place: geoip, locale ---------------------------------------------
	let localeConfig: Config = {};
	if (pyTruthy(geoip)) {
		utilsDeps.geoipAllowed(); // Assert that geoip is allowed
		let ip = geoip as string | true;
		if (ip === true) {
			ip = await utilsDeps.publicIp(
				proxy ? ProxyHelper.asString(proxy) : undefined,
			);
		}
		const geoConfig = (await utilsDeps.getGeolocation(ip, geoip_db)).asConfig();
		for (const [key, value] of Object.entries(geoConfig)) {
			if (key.startsWith("locale:")) localeConfig[key] = value;
			else setDefault(config, key, value);
		}
		// Without a proxy, a site that has an IPv6 address sees this host's,
		// not the IPv4 address the identity was drawn from. Keep IPv6 only when
		// it places the host where the identity does.
		if (
			!launch &&
			!proxy &&
			validIPv4(ip) &&
			!(await keepsIpv6(geoConfig, geoip_db, i_know_what_im_doing))
		)
			config["network:ipv4Only"] = true;
		// Behind a proxy, WebRTC sees the network of a machine at the exit
		// (patch 0031): its one adapter has the exit's address.
		if (pyTruthy(proxy) && !block_webrtc)
			setDefault(config, validIPv4(ip) ? "webrtc:ipv4" : "webrtc:ipv6", ip);
	} else if (
		pyTruthy(proxy) &&
		!String(proxy?.server ?? "").includes("localhost") &&
		!String(proxy?.server ?? "").includes("127.0.0.1") &&
		!isDomainSet(config, "geolocation:")
	) {
		// This is a very bad idea; the warning cannot be silenced.
		LeakWarning.warn(loadWarnings().proxy_without_geoip);
	}

	if (pyTruthy(locale)) {
		localeConfig = {};
		await handleLocales(locale as string | string[], localeConfig);
	}
	// Chrome serves navigator.languages and Accept-Language from one pref, which
	// --accept-lang sets, so the config does not repeat it: an off-the-record
	// context swaps the pref's list, and a pinned copy would then disagree.
	const languages: string[] | null = pyTruthy(config["navigator.languages"])
		? config["navigator.languages"]
		: languagesFor(localeConfig);

	if (launch) {
		// The window, and so the screen it sits on, is the browser's: a
		// context's machine is drawn with the launch's screen where fpgen has
		// one. A screen rescaled from a zoomed ratio (repairDevicePixelRatio)
		// may be no record's, and any machine then stands under that geometry.
		const width = launch["screen.width"];
		const height = launch["screen.height"];
		screen = new Screen({
			minWidth: width,
			maxWidth: width,
			minHeight: height,
			maxHeight: height,
		});
		window = undefined;
	}
	// A caller who names the user agent themselves has pinned the identity.
	const drawn =
		(fingerprint === undefined || fingerprint === null) &&
		!("navigator.userAgent" in config);
	if (drawn) {
		// The core count the identity ends up reporting (below), which a drawn
		// Mac's GPU has to fit.
		const hostCpu = utilsDeps.hostCpu();
		const canPin = hostCpu.canPinHost ?? cpuAffinity.supported();
		let fixedCores: unknown;
		if (launch) {
			fixedCores = launch["navigator.hardwareConcurrency"];
		} else if (callerKeys.has("navigator.hardwareConcurrency")) {
			fixedCores = config["navigator.hardwareConcurrency"];
		} else if (!(pin_cpu_cores && canPin)) {
			fixedCores = reportedCores(null, false, hostCpu);
		} else {
			fixedCores = null; // the pinned draw keeps its own count, capped
		}
		const finalCores = (drawn: unknown): number | null => {
			if (fixedCores !== null && fixedCores !== undefined)
				return fixedCores as number;
			return reportedCores(drawn, Boolean(pin_cpu_cores), hostCpu);
		};
		const draw = (bound: Screen | null | undefined) =>
			drawFingerprint(
				osOption,
				bound,
				window,
				webgl_config,
				languages?.[0],
				cpu,
				finalCores,
				typeof fixedCores === "number" && Number.isInteger(fixedCores)
					? fixedCores
					: null,
				served,
			);
		try {
			fingerprint = await draw(screen ?? displayBound);
		} catch (err) {
			if (!launch || !noRecordedMachine(err)) throw err;
			fingerprint = await draw(null);
		}
	} else if (fingerprint !== undefined && fingerprint !== null) {
		if (pyTruthy(webgl_config)) {
			throw new ValueError(
				"webgl_config draws the fingerprint; it cannot be combined with `fingerprint`",
			);
		}
		if (!i_know_what_im_doing) checkCustomFingerprint(fingerprint);
		if (pyTruthy(window)) {
			fingerprint = {
				...fingerprint,
				screen: {
					...(pyTruthy(fingerprint.screen) ? fingerprint.screen : {}),
				},
				window: {
					...(pyTruthy(fingerprint.window) ? fingerprint.window : {}),
				},
			};
			const [width, height] = window as [number, number];
			handleWindowSize(fingerprint, width, height);
		}
	} else if (pyTruthy(webgl_config)) {
		throw new ValueError(
			"webgl_config draws the fingerprint; it cannot be combined with a user agent in `config`",
		);
	}

	const native =
		drawn &&
		rendering !== "spoofed" &&
		!pyTruthy(webgl_config) &&
		(cpu === undefined || cpu === null) &&
		!isDomainSet(config, "webGl:", "webGl2:", "webGpu:") &&
		fingerprintOs(fingerprint as Config) === utilsDeps.osName();
	if (native) {
		const { gpu, gpuInfo, webgl, webgl2, ...rest } = fingerprint as Config;
		fingerprint = rest;
		// The CPU beside the browser's own GPU is the host's too.
		setDefault(
			config,
			"userAgentData.architecture",
			utilsDeps.hostArch() === "arm64" ? "arm" : "x86",
		);
	}

	if (fingerprint !== undefined && fingerprint !== null) {
		mergeInto(
			config,
			fromFpgen(
				fingerprint,
				milestone,
				buildProduct(browserBinary) === "chrome",
			),
		);
	}
	if (recorded) {
		const kept = Object.fromEntries(
			Object.entries(recorded).filter(([k]) => !callerKeys.has(k)),
		);
		Object.assign(config, kept);
		for (const key of Object.keys(kept)) {
			if (key !== "navigator.hardwareConcurrency") callerKeys.add(key);
		}
		userSetScreenWindow ||= isDomainSet(kept, "screen.", "window.");
	}
	// Patch 0012 shows the host's voices only when the key is absent, so it is
	// always sent: the recorded list, or none, never the host's.
	if (!("voices" in config)) config.voices = [];

	const targetOs = getTargetOs(config);
	// A context's OS is its launch's, which passed.
	if (!launch) {
		checkOsPolicy([OS_NAMES[targetOs]], i_know_what_im_doing, browserBinary);
	}

	setDefault(
		config,
		"navigator.userAgent",
		clienthints.buildUserAgent({ milestone, fullVersion, os: targetOs }),
	);
	setDefault(config, "navigator.platform", clienthints.NAV_PLATFORM[targetOs]);
	const cpuClaim =
		cpu !== undefined && cpu !== null
			? coherence.resolveCpu(cpu, targetOs)
			: null;
	if (cpuClaim) setDefault(config, "userAgentData.architecture", cpuClaim[0]);
	clienthints.fillClientHints(config, targetOs, fullVersion);

	// The core count a page can measure is the host's, unless the browser is
	// pinned to the drawn one.
	const drawnCores = config["navigator.hardwareConcurrency"];
	if (launch) {
		// Measurable parallelism is the process's, pinned or not.
		config["navigator.hardwareConcurrency"] =
			launch["navigator.hardwareConcurrency"];
	} else if (!callerKeys.has("navigator.hardwareConcurrency")) {
		fixHardwareConcurrency(config, Boolean(pin_cpu_cores), utilsDeps.hostCpu());
	}
	redrawDeviceMemory(config, targetOs, drawnCores, callerKeys);
	if (cpuClaim) {
		const misfit = coherence.cpuMisfit(
			config["webGl:renderer"],
			config["navigator.hardwareConcurrency"],
			targetOs,
			...cpuClaim,
		);
		if (misfit) {
			throw new ValueError(`cpu=${pyRepr(cpu)}: no machine has ${misfit}`);
		}
	}

	// ---- fonts -------------------------------------------------------------
	if (custom_fonts_only) {
		if (!pyTruthy(fonts)) {
			throw new ValueError("custom_fonts_only=True needs `fonts`");
		}
		LeakWarning.warn(loadWarnings().custom_fonts_only, i_know_what_im_doing);
		config.fonts = [...new Set(fonts)];
	} else if (pyTruthy(fonts)) {
		const base: string[] = pyTruthy(config.fonts)
			? config.fonts
			: ESSENTIAL_FONTS[targetOs];
		config.fonts = [...new Set([...base, ...(fonts as string[])])];
	}

	// ---- devices, keyboard, colours ---------------------------------------
	setDefault(config, "mediaDevices:enumerated", [
		...DEFAULT_MEDIA_DEVICES[targetOs],
	]);
	// A desktop on mains power, as Chrome reports one with no battery. A frozen
	// discharging level would be the tell; a caller can still claim one.
	setDefault(config, "battery:charging", true);
	setDefault(config, "battery:level", 1);
	const layout = keyboardLayoutMap(targetOs);
	if (layout) setDefault(config, "keyboard.layoutMap", layout);
	const colors = SYSTEM_COLORS[OS_NAMES[targetOs]];
	if (pyTruthy(colors)) {
		// Windows changed its highlight colour in the builds that report 19.
		const major = String(config["userAgentData.platformVersion"] ?? "").split(
			".",
		)[0];
		setDefault(config, "systemColors", {
			...colors,
			...SYSTEM_COLORS[`${OS_NAMES[targetOs]}-${major}`],
		});
	}

	// ---- canvas ------------------------------------------------------------
	// Canvas pixels are the host's rendering. On another OS Brave's farbling
	// (patch 0047) hides the host's hash; on the host's OS farbling is itself
	// the tell a page can see (ci/tribal-rules.yml: no-readback-noise).
	let farble = canvas_noise;
	if (farble === undefined || farble === null) {
		farble = targetOs !== utilsDeps.osName();
		if (farble)
			LeakWarning.warn(loadWarnings().canvas_noise, i_know_what_im_doing);
	}
	if (farble)
		setDefault(config, "canvas:farblingToken", utilsDeps.farblingToken());

	// ---- geometry ----------------------------------------------------------
	if (launch) {
		for (const key of Object.keys(config)) {
			if (isLaunchGeometry(key)) delete config[key];
		}
		for (const [key, value] of Object.entries(launch)) {
			if (isLaunchGeometry(key)) config[key] = value;
		}
	} else if (!userSetScreenWindow) {
		coherence.repairDevicePixelRatio(
			config,
			targetOs,
			window ? ["window.outerWidth", "window.outerHeight"] : [],
		);
		raiseScreenToModernFloor(config);
		coherence.repairScreenOrientation(config);
		let boundW: number | null = null;
		let boundH: number | null = null;
		if (displayBound !== null) {
			// A virtual display is measured in device pixels, and the window
			// renders at the identity's ratio.
			const scale = virtualDisplay
				? num(config["window.devicePixelRatio"] || 1)
				: 1;
			boundW = Math.trunc(num(displayBound.maxWidth) / scale);
			boundH = Math.trunc(num(displayBound.maxHeight) / scale);
			clampScreenToDisplay(config, boundW, boundH);
		}
		if (targetOs === "mac") {
			fitMacScreen(config, boundW, boundH, config["webGl:renderer"]);
		}
		fixScreenNoTaskbar(config, targetOs);
		clampWindowDimensions(config);
		clampWindowPosition(config);
		snapWindowToDevicePixels(config);
	}

	// ---- coherence ---------------------------------------------------------
	const kept = new Set(callerKeys);
	if (launch) {
		for (const key of Object.keys(config)) {
			if (isLaunchGeometry(key)) kept.add(key);
		}
		kept.add("navigator.hardwareConcurrency");
	}
	const violations = coherence.apply(config, targetOs, kept);
	warnKeptIncoherent(violations);
	const fatal = violations.filter((v) => coherence.FATAL_RULES.has(v.rule));
	if (fatal.length && !i_know_what_im_doing) {
		throw new IncoherentIdentity(
			"Camouwolf refuses to launch an identity that contradicts itself:\n  - " +
				fatal.map((v) => v.detail).join("\n  - ") +
				"\nFix `config`, or pass i_know_what_im_doing=True to launch anyway.",
		);
	}

	const identityCpu = coherence.cpuIdentity(
		config["webGl:renderer"],
		config["navigator.hardwareConcurrency"],
		targetOs,
		config["userAgentData.architecture"],
		cpuClaim ? cpuClaim[1] : null,
	);
	if (identityCpu && !native) setDefault(config, "cpu:identity", identityCpu);
	// The architecture, not cpu:identity: that is unset where any x86 maker fits.
	if (
		config["userAgentData.architecture"] === "x86" &&
		utilsDeps.hostArch() === "arm64"
	) {
		LeakWarning.warn(loadWarnings().x86_identity_on_arm, i_know_what_im_doing);
	}

	validateConfig(config, browserBinary);

	return { languages, targetOs };
}

/**
 * Builds the Playwright launch options for a Camouwolf browser. Accepts all
 * Playwright Chromium launch options, along with those of LaunchOptions. An
 * option left unset takes its value from camouwolf.defaults.json and the
 * user's own defaults file (`camouwolf defaults`).
 */
export async function launchOptions(
	options: LaunchOptions = {},
): Promise<Record<string, any>> {
	return buildLaunchOptions(launchDefaults(options));
}

async function buildLaunchOptions({
	config,
	os,
	block_images,
	block_webrtc,
	block_webgl,
	disable_coop,
	instant_animations,
	show_cursor,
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
	chrome_version,
	ff_version,
	headless,
	main_world_eval: _main_world_eval,
	allow_addon_new_tab,
	executable_path,
	browser,
	chromium_prefs,
	firefox_user_prefs,
	proxy,
	enable_cache,
	args,
	env,
	i_know_what_im_doing,
	debug,
	virtual_display,
	virtual_display_size,
	pin_cpu_cores,
	canvas_noise,
	rendering,
	passthrough,
	telemetry,
	...playwrightOptions
}: LaunchOptions): Promise<Record<string, any>> {
	if (passthrough) {
		checkPassthrough(PRODUCT, {
			config,
			os,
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
			chrome_version,
		});
	}

	checkRendering(rendering, Boolean(passthrough), {
		webgl_config,
		cpu,
		fingerprint,
		fingerprint_preset,
		config: isDomainSet(
			(config ?? {}) as Config,
			"navigator.userAgent",
			"userAgentData.architecture",
			"cpu:",
			"webGl:",
			"webGl2:",
			"webGpu:",
		),
	});

	// ---- options with no Chromium equivalent ------------------------------
	if (pyTruthy(firefox_user_prefs)) {
		throw new NotImplementedError(
			"firefox_user_prefs has no Chromium equivalent. Pass command-line switches in `args`, or " +
				"Chromium preferences in `chromium_prefs` together with persistent_context=True and a user_data_dir.",
		);
	}
	if (ff_version !== undefined && ff_version !== null) {
		throw new NotImplementedError(
			"ff_version is Camoucat's option. Use chrome_version (a Chromium milestone).",
		);
	}
	if (fingerprint_preset === true) {
		throw new ValueError(
			"fingerprint_preset=True picks a bundled preset, and Camouwolf bundles none: Camoucat's " +
				"presets are recorded from Firefox. Pass a preset recorded from Chrome as a dict, or leave " +
				"it unset to draw an fpgen fingerprint.",
		);
	}
	const preset = pyTruthy(fingerprint_preset)
		? presetIdentity(fingerprint_preset)
		: null;
	// main_world_eval: nothing to switch on. Playwright evaluates in the page's
	// main world on Chromium.

	// The launch fills these in, so it works on copies: a caller's object
	// reused for a second launch would otherwise carry the first identity's
	// values in, as if the caller had set them.
	config = { ...config };
	addons = [...(addons ?? [])];
	args = [...(args ?? [])];
	readCertificatePaths(config);

	headless ??= false;
	i_know_what_im_doing ??= false;
	normalize(humanize);

	// Keep per-launch overrides isolated from the process environment and from
	// mappings supplied by callers. In particular, DISPLAY must not outlive the
	// virtual display that owns it.
	const environ = utilsDeps.environ();
	env = env == null ? ({ ...environ } as EnvVars) : { ...env };
	utilsDeps.ensureBrowserProfileDir(env);
	// Chromium built without Google's keys says so in a bar on the startup tab,
	// which takes its height from the page. "no" is Chromium's own way to turn it off.
	env.GOOGLE_API_KEY ??= "no";

	// ---- the binary --------------------------------------------------------
	// CAMOUWOLF_EXECUTABLE_PATH points every launch at a specific build without
	// threading the path through each call site.
	const envExecutable = (environ.CAMOUWOLF_EXECUTABLE_PATH ?? "").trim();
	if (browser) {
		if (executable_path || envExecutable) {
			throw new ValueError(
				`browser=${pyRepr(browser)} selects an installed build, but ` +
					`${executable_path ? "executable_path" : "CAMOUWOLF_EXECUTABLE_PATH"} ` +
					"names a binary too. Pass one of them.",
			);
		}
		executable_path = utilsDeps.selectedLaunchPath(browser);
	} else if (executable_path == null && envExecutable) {
		executable_path = envExecutable;
	}
	let browserBinary: string;
	if (executable_path != null) {
		browserBinary = path.resolve(String(executable_path));
	} else {
		if (rendering === "pro" && !utilsDeps.getActivePath()) {
			// What would be downloaded is a standard build.
			throw new ProNotAvailable(PRO_NOT_AVAILABLE);
		}
		// Python's launch_path() downloads the browser when none is installed;
		// here that download is async, so it is awaited first.
		await utilsDeps.ensureCamouwolfInstalled();
		browserBinary = utilsDeps.launchPath();
	}
	const proBuild = readBuild(browserBinary);
	if (proBuild) refuseLocalRendering(rendering, passthrough, virtual_display);
	else if (rendering === "pro") throw new ProNotAvailable(PRO_NOT_AVAILABLE);
	const [browserProxy, proxyCredentials] = splitProxyCredentials(
		proxy,
		browserInterface(browserBinary),
	);
	utilsDeps.warnIfPackageOutdated();

	// ---- headless rendering ------------------------------------------------
	// Headed renders on the host's GPU where it has one; so does headless, when a
	// launch through EGL reads a hardware renderer. Without one, Chrome turns
	// WebGL off on EGL rather than fall back, so headless keeps SwiftShader.
	// A Pro build renders on neither, and the host's GPU is not asked.
	if (
		headless === true &&
		!proBuild &&
		utilsDeps.osName() === "lin" &&
		!args.some(
			(a) => a.startsWith("--use-angle=") || a.startsWith("--use-gl="),
		) &&
		rendersOnHardware(
			await utilsDeps.hostGpu(browserBinary, true, env, [
				HEADLESS_GPU_SWITCH,
				...args,
			]),
		)
	) {
		args.unshift(HEADLESS_GPU_SWITCH);
	}

	// ---- display -----------------------------------------------------------
	const ownedDisplay =
		virtual_display instanceof VirtualDisplay ? virtual_display : null;
	let displaySize = virtual_display_size;
	if (ownedDisplay?.fixed) displaySize = ownedDisplay.size;
	if (virtual_display) {
		if (!ownedDisplay) env.DISPLAY = virtual_display as string;
		// The virtual display is X11. A host session that exports
		// WAYLAND_DISPLAY would otherwise send the window to the real desktop.
		env.GDK_BACKEND = "x11";
		delete env.WAYLAND_DISPLAY;
		args.unshift("--ozone-platform=x11");
	}

	// ---- the identity ------------------------------------------------------
	let languages: string[] | null | undefined;
	let targetOs: TargetOS;
	if (passthrough) {
		// The host's own device: no identity, so nothing to place, size or name.
		warnPassthrough(PRODUCT, proxy, i_know_what_im_doing);
		targetOs = utilsDeps.osName();
	} else {
		if (!i_know_what_im_doing) warnManualConfig(config);

		let osOption: ListOrString | null | undefined = os;
		if (preset) {
			if (
				pyTruthy(os) ||
				pyTruthy(webgl_config) ||
				(fingerprint !== undefined && fingerprint !== null)
			) {
				throw new ValueError(
					"fingerprint_preset names the OS and GPU; it cannot be combined with os, " +
						"webgl_config or fingerprint",
				);
			}
			osOption = preset.os;
			webgl_config = preset.webglConfig;
		}
		const host = OS_NAMES[utilsDeps.osName()];
		if (proBuild && !pyTruthy(osOption)) osOption = "windows";
		if (pyTruthy(osOption)) {
			checkValidOs(osOption as ListOrString);
		} else if (pyTruthy(webgl_config) && (cpu === undefined || cpu === null)) {
			throw new ValueError("OS must be set when using webgl_config");
		}
		if (rendering === "host") {
			const asked = [osOption].flat();
			if (pyTruthy(osOption) && (asked.length !== 1 || asked[0] !== host)) {
				throw new ValueError(
					`rendering='host' needs an identity on this host's OS, ${host}; got os=${pyRepr(osOption)}`,
				);
			}
			osOption = host;
		} else if (rendering === "spoofed") {
			LeakWarning.warn(loadWarnings().spoofed_gpu, i_know_what_im_doing);
		}
		const osAsked = pyTruthy(osOption);
		if (cpu !== undefined && cpu !== null) {
			osOption = osesForCpu(
				cpu,
				osAsked ? (osOption as ListOrString) : proRenders(host),
			);
		}
		let served: Set<string> | null = null;
		if (proBuild) {
			checkProIdentity(osOption as ListOrString, config, fingerprint);
			served = await servedGpus(proBuild);
			if (webgl_config?.length) checkServed(webgl_config[1], served);
		} else {
			osOption = standardIdentityOs(
				osOption,
				host,
				warningText,
				i_know_what_im_doing,
				osAsked,
			);
		}

		// The identity has to match the Chromium that actually runs.
		let fullVersion = resolveVersion(browserBinary);
		const ownMilestone = Number.parseInt(fullVersion.split(".", 1)[0], 10);
		if (
			chrome_version !== undefined &&
			chrome_version !== null &&
			Math.trunc(Number(chrome_version)) !== ownMilestone
		) {
			LeakWarning.warn(loadWarnings().chrome_version, i_know_what_im_doing);
			fullVersion = `${Math.trunc(Number(chrome_version))}.0.0.0`;
		}

		// A real display bounds the screen the identity may claim; so does a
		// virtual one of fixed size, which the real window has to fit on. One the
		// launcher sizes is fitted to the identity instead.
		let displayBound: Screen | null = null;
		if (headless !== true) {
			if (pyTruthy(displaySize)) {
				const [width, height] = displaySize as [number, number];
				displayBound = new Screen({ maxWidth: width, maxHeight: height });
			} else if (!virtual_display && utilsDeps.hasDisplay(env)) {
				const display = utilsDeps.largestDisplay();
				if (display) {
					displayBound = new Screen({
						maxWidth: display.width,
						maxHeight: display.height,
					});
				}
			}
		}

		({ languages, targetOs } = await drawIdentity(config, {
			os: osOption,
			webgl_config,
			geoip,
			geoip_db,
			proxy,
			block_webrtc,
			locale,
			fingerprint,
			screen: screen ? toScreen(screen) : null,
			window,
			fonts,
			custom_fonts_only,
			pin_cpu_cores,
			fullVersion,
			i_know_what_im_doing,
			browserBinary,
			displayBound,
			virtualDisplay: Boolean(virtual_display),
			cpu,
			recorded: preset?.config,
			canvas_noise,
			rendering,
			served,
		}));
		// A GPU the caller's fingerprint or config names is not drawn from them.
		if (served) checkServed(config["webGl:renderer"], served);
	}

	// ---- browser behaviour ------------------------------------------------
	setDefault(config, "allowAddonNewtab", Boolean(allow_addon_new_tab));
	if (instant_animations) {
		LeakWarning.warn(loadWarnings().instant_animations, i_know_what_im_doing);
		config.instantAnimations = true;
	}
	if (show_cursor) config.showcursor = true;
	Object.assign(config, proxyCredentials);

	// ---- switches ----------------------------------------------------------
	if (block_images) {
		LeakWarning.warn(loadWarnings().block_images, i_know_what_im_doing);
		args.push("--blink-settings=imagesEnabled=false");
	}
	// A proxied context's WebRTC already leaves through the proxy (patch 0031);
	// this keeps it to TCP through the proxy, with no UDP at all.
	if (block_webrtc) {
		args.push(WEBRTC_BLOCK_SWITCH);
	}
	if (block_webgl) {
		LeakWarning.warn(loadWarnings().block_webgl, i_know_what_im_doing);
		args.push("--disable-webgl", "--disable-webgl2");
	}
	if (enable_cache === false) args.push("--disk-cache-size=1");

	utilsDeps.addDefaultAddons(addons, exclude_addons);
	if (addons.length) {
		utilsDeps.confirmPaths(addons);
		args.push(
			`--load-extension=${addons.map((p) => path.resolve(p)).join(",")}`,
		);
	}
	// A repeated --disable-features replaces Playwright's own list (Chromium
	// reads the last one): only the launcher's own features are disabled, so
	// Playwright's defaults (ThirdPartyStoragePartitioning, ...) stay on as in
	// stock Chrome.
	const disabled = [...LAUNCHER_DISABLED_FEATURES];
	if (disable_coop) {
		LeakWarning.warn(loadWarnings().disable_coop, i_know_what_im_doing);
		disabled.push("CrossOriginOpenerPolicy");
	}
	if (debug) args.push("--enable-logging=stderr");
	// Chrome 137+ ignores --load-extension unless this feature is off.
	if (addons.length) disabled.push("DisableLoadExtensionCommandLineSwitch");
	args.push(`--disable-features=${disabled.join(",")}`);

	const audit = auditSwitches(args, !i_know_what_im_doing);
	let launchArgs = audit.args;
	if (debug) {
		for (const [arg, reason] of audit.dropped) {
			utilsDeps.print(`[camouwolf] dropped ${arg}: ${reason}`);
		}
	}

	// The switches the audit refuses from a caller are the ones the launcher
	// derives from the identity, so the window, the UI language and the
	// Accept-Language header cannot disagree with it.
	// Chrome rounds the window through device pixels, so the switches carry the
	// input it reads back as the claimed window.
	const dpr = num(config["window.devicePixelRatio"] || 1);
	const outerWidth = config["window.outerWidth"];
	const outerHeight = config["window.outerHeight"];
	const screenX = config["window.screenX"];
	const screenY = config["window.screenY"];
	const hasPosition =
		screenX !== null &&
		screenX !== undefined &&
		screenY !== null &&
		screenY !== undefined;
	if (pyTruthy(outerWidth) && pyTruthy(outerHeight)) {
		const [x, width] = windowSwitchBounds(
			Math.trunc(num(screenX || 0)),
			Math.trunc(num(outerWidth)),
			dpr,
		);
		const [y, height] = windowSwitchBounds(
			Math.trunc(num(screenY || 0)),
			Math.trunc(num(outerHeight)),
			dpr,
		);
		launchArgs.push(`--window-size=${width},${height}`);
		if (hasPosition) launchArgs.push(`--window-position=${x},${y}`);
	} else if (hasPosition) {
		launchArgs.push(
			`--window-position=${Math.trunc(num(screenX))},${Math.trunc(num(screenY))}`,
		);
	}
	const screenInfo = headless === true ? headlessScreenInfo(config) : null;
	if (screenInfo) launchArgs.push(screenInfo);
	if (languages && pyTruthy(languages)) {
		launchArgs.push(`--lang=${languages[0]}`);
		launchArgs.push(`--accept-lang=${languages.join(",")}`);
		if (utilsDeps.osName() === "lin") {
			// Chromium on Linux takes its UI locale from the environment.
			env.LANGUAGE = languages[0].replaceAll("-", "_");
		}
	}
	launchArgs = mergeListSwitches(launchArgs);

	// ---- chromium_prefs ----------------------------------------------------
	if (pyTruthy(chromium_prefs)) {
		const userDataDir =
			playwrightOptions.user_data_dir ?? playwrightOptions.userDataDir;
		if (!userDataDir) {
			throw new ValueError(
				"chromium_prefs are written to the profile, so they need a persistent context: pass " +
					"persistent_context=True and user_data_dir=. For a non-persistent launch, use `args` " +
					"(command-line switches) instead.",
			);
		}
		writeChromiumPrefs(String(userDataDir), chromium_prefs as Config);
	}

	// ---- environment -------------------------------------------------------
	if (ownedDisplay) {
		const dpr = num(config["window.devicePixelRatio"] || 1);
		const width = config["screen.width"] || config["window.outerWidth"];
		const height = config["screen.height"] || config["window.outerHeight"];
		if (width && height)
			ownedDisplay.fit(Math.ceil(width * dpr), Math.ceil(height * dpr));
		env.DISPLAY = await ownedDisplay.get();
	}
	if (debug) {
		// Python pretty-prints with pprint(); the layout differs, the content
		// does not.
		utilsDeps.print("[DEBUG] Config:");
		utilsDeps.print(
			inspect(maskedConfig(config), { depth: null, sorted: true }),
		);
	}
	// A passthrough launch keeps the host's fonts and timezone: only the
	// behaviour keys go to the browser.
	Object.assign(
		env,
		passthrough
			? configEnvVars(config)
			: getEnvVars(config, targetOs, browserBinary),
	);

	const ignored =
		playwrightOptions.ignore_default_args ??
		playwrightOptions.ignoreDefaultArgs;
	delete playwrightOptions.ignore_default_args;
	delete playwrightOptions.ignoreDefaultArgs;
	const ignoreDefaultArgs: true | string[] =
		ignored === true
			? true
			: [
					...new Set<string>([
						...IGNORED_DEFAULT_ARGS,
						...(headless === true ? PLAYWRIGHT_HEADLESS_ARGS : []),
						...(passthrough ? [SOFTWARE_WEBGL_SWITCH] : []),
						...(ignored || []),
					]),
				];

	// The opt-out travels with the options, so NewBrowser({ from_options }) keeps it.
	if (telemetry === false) env[TELEMETRY_ENV] = "0";

	// Last, so nothing that can still fail runs while the lease is held.
	if (proBuild) Object.assign(env, await takeLease(proBuild, config));

	return {
		executablePath: browserBinary,
		args: launchArgs,
		env,
		headless,
		ignoreDefaultArgs,
		...(pyTruthy(browserProxy) ? { proxy: browserProxy } : {}),
		...playwrightOptions,
	};
}
