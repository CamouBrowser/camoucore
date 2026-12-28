/**
 * The canvas renders on the host: an identity on the host's OS that names no
 * GPU keeps the browser's own (native: nothing probed, nothing written), and
 * any other gets the canvas placeholder.
 * Twin of python/camoucat/tests/test_host_rendering.py.
 */
import * as fs from "node:fs";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import {
	configOf,
	HOME,
	quietly,
	restoreDeps,
	SCRATCH,
	stubHost,
	utils,
	warnings,
} from "./launch-host.js";

const { NewContext } = await import("../src/sync_api.js");
const hostRendering = await import("../src/host_rendering.js");
const {
	BASELINE_OVERRIDES_PREF,
	CANVAS_PLACEHOLDER_TARGETS,
	FEATURE_BLOCKED_DEVICE,
	hasCanvasPlaceholder,
	setWebgpu,
	WEBGPU_BLOCKLIST_PREF,
} = hostRendering;
type Gpu = import("../src/host_rendering.js").Gpu;
// Imported after launch-host, which has to set the cache directory first.
const { MODEL } = await import("./fpgen-setup.js");
const { intelMacGpu } = await import("./recorded-gpus.js");

const deps = utils.utilsDeps;
const HOST_GPU: Gpu = ["AMD", "Radeon HD 3200 Graphics, or similar"];
const OTHER_GPU: Gpu = [
	"NVIDIA Corporation",
	"NVIDIA GeForce GTX 980, or similar",
];
const WINDOWS_GPU: Gpu = [
	"Google Inc. (NVIDIA)",
	"ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
];

afterEach(() => {
	restoreDeps();
	vi.restoreAllMocks();
});
afterAll(() => fs.rmSync(SCRATCH, { recursive: true, force: true }));

/** A host of `osKey`. Nothing launches a browser to read its GPU. */
function onHost(osKey: "lin" | "win" | "mac" = "lin"): void {
	stubHost();
	deps.hostOsKey = () => osKey;
}

async function launch(opts: Record<string, any>) {
	const options = await quietly(() =>
		utils.launchOptions({ env: { HOME }, i_know_what_im_doing: true, ...opts }),
	);
	return { options, config: configOf(options) };
}

const placeholder = (options: Record<string, any>) =>
	hasCanvasPlaceholder(options.firefoxUserPrefs);

/** [navigator.gpu exposed, requestAdapter() blocked] for these launch options. */
const webgpu = (options: Record<string, any>) => [
	options.firefoxUserPrefs["dom.webgpu.enabled"],
	options.firefoxUserPrefs[WEBGPU_BLOCKLIST_PREF] === FEATURE_BLOCKED_DEVICE,
];

const gpuOf = (config: Record<string, any>) => [
	config["webGl:vendor"],
	config["webGl:renderer"],
];

const gpuKeys = (config: Record<string, any>) =>
	Object.keys(config).filter((k) => k.startsWith("webGl"));

it("the launcher has no GPU probe", () => {
	expect("hostGpu" in deps).toBe(false);
	expect("hostGpu" in hostRendering).toBe(false);
});

describe.skipIf(!MODEL.ok)("the host's OS", () => {
	it.each([
		["linux", "lin"],
		["windows", "win"],
		["macos", "mac"],
	] as const)("an identity on the host's OS (%s) is native", async (osName, osKey) => {
		onHost(osKey);
		const { options, config } = await launch({ os: osName });

		const prefs = options.firefoxUserPrefs;
		expect(gpuKeys(config)).toEqual([]);
		expect(placeholder(options)).toBe(false);
		// WebGL, WebGPU and the CPU are the browser's own, as in stock Firefox.
		expect("webgl.force-enabled" in prefs).toBe(false);
		expect("webgl.enable-webgl2" in prefs).toBe(false);
		expect("dom.webgpu.enabled" in prefs).toBe(false);
		expect(WEBGPU_BLOCKLIST_PREF in prefs).toBe(false);
		expect("cpu:arch" in config).toBe(false);
		expect("cpu:manufacturer" in config).toBe(false);
		expect(prefs["general.cpu_identity"] ?? 0).toBe(0);
	});

	it("a named CPU is still claimed", async () => {
		onHost();
		const { config } = await launch({
			os: "linux",
			cpu: { arch: "x86", manufacturer: "amd" },
		});

		expect(config["cpu:manufacturer"]).toBe("amd");
	});

	it("a native identity needs no warning", async () => {
		onHost();
		const { error, warnings: caught } = await warnings.recordWarnings(() =>
			utils.launchOptions({ env: { HOME }, os: "linux" }),
		);
		if (error) throw error;

		expect(caught.some((w) => w.message.includes("canvas_noise"))).toBe(false);
	});

	it.each([
		[{ webgl_config: OTHER_GPU }, OTHER_GPU],
		[
			{
				config: {
					"webGl:vendor": OTHER_GPU[0],
					"webGl:renderer": OTHER_GPU[1],
				},
			},
			OTHER_GPU,
		],
		// The host's own GPU is not read, so naming it is naming a GPU.
		[{ webgl_config: HOST_GPU }, HOST_GPU],
	])("a named GPU is kept and covers the canvas (%j)", async (named, gpu) => {
		onHost();
		const { options, config } = await launch({ os: "linux", ...named });

		expect(gpuOf(config)).toEqual(gpu);
		expect(placeholder(options)).toBe(true);
	});

	it("a named GPU stays uncovered on request", async () => {
		onHost();
		const { options } = await launch({
			os: "linux",
			webgl_config: OTHER_GPU,
			canvas_noise: false,
		});

		expect(placeholder(options)).toBe(false);
	});

	it("noise on request covers the canvas and draws a GPU", async () => {
		onHost();
		const { options, config } = await launch({
			os: "linux",
			canvas_noise: true,
		});

		expect(placeholder(options)).toBe(true);
		expect(gpuOf(config).every(Boolean)).toBe(true);
	});

	it("blocked WebGL stays blocked", async () => {
		onHost();
		const { options, config } = await launch({
			os: "linux",
			block_webgl: true,
		});

		expect(options.firefoxUserPrefs["webgl.disabled"]).toBe(true);
		expect(gpuKeys(config)).toEqual([]);
		expect(placeholder(options)).toBe(false);
	});
});

describe("planRendering", () => {
	it.each([
		["lin", undefined, null, [false, true]],
		["lin", false, null, [false, true]],
		["lin", true, null, [true, false]],
		["lin", undefined, OTHER_GPU, [true, false]],
		["lin", false, OTHER_GPU, [false, false]],
		["win", undefined, null, [true, false]],
		["win", false, null, [false, false]],
	] as const)("%s, canvas_noise %s, named %j", (targetOs, canvasNoise, named, planned) => {
		deps.hostOsKey = () => "lin";
		expect(
			utils.planRendering(targetOs, canvasNoise, named as Gpu | null),
		).toEqual(planned);
	});
});

describe.skipIf(!MODEL.ok)("another OS", () => {
	it("the canvas is covered", async () => {
		onHost();
		const { options, config } = await launch({ os: "windows" });

		expect(placeholder(options)).toBe(true);
		expect(gpuOf(config).every(Boolean)).toBe(true);
	});

	it("covering the canvas warns", async () => {
		onHost();
		const { error, warnings: caught } = await warnings.recordWarnings(() =>
			utils.launchOptions({ env: { HOME }, canvas_noise: true }),
		);
		if (error) throw error;

		expect(
			caught.some(
				(w) =>
					w.category === "LeakWarning" &&
					w.message.includes("canvas_noise: false") &&
					// The claimed WebGL limits are not backed by the host either (camoucore#12).
					w.message.includes("WebGL limits"),
			),
		).toBe(true);
	});

	it("it can be turned off", async () => {
		onHost();
		const { options } = await launch({ os: "windows", canvas_noise: false });

		expect(placeholder(options)).toBe(false);
	});

	it("caller overrides are kept", async () => {
		onHost();
		const { options } = await launch({
			os: "windows",
			firefox_user_prefs: {
				[BASELINE_OVERRIDES_PREF]: "-MaxTouchPointsCollapse",
			},
		});

		expect(options.firefoxUserPrefs[BASELINE_OVERRIDES_PREF]).toBe(
			["-MaxTouchPointsCollapse", ...CANVAS_PLACEHOLDER_TARGETS].join(","),
		);
	});
});

describe.skipIf(!MODEL.ok)("WebGPU", () => {
	it("Windows on another host has no adapter", async () => {
		onHost();
		const { options } = await launch({ os: "windows" });

		expect(webgpu(options)).toEqual([true, true]);
	});

	it("a named GPU on the host's OS has no adapter", async () => {
		onHost("win");
		const { options } = await launch({
			os: "windows",
			webgl_config: WINDOWS_GPU,
		});

		expect(webgpu(options)).toEqual([true, true]);
	});

	it("a native Windows identity keeps the browser's adapter", async () => {
		onHost("win");
		const { options } = await launch({ os: "windows" });

		expect(webgpu(options)).toEqual([undefined, false]);
	});

	it("caller prefs are kept", async () => {
		onHost();
		const { options } = await launch({
			os: "windows",
			firefox_user_prefs: { "dom.webgpu.enabled": false },
		});

		expect(webgpu(options)).toEqual([false, false]);
	});

	it("a caller pref set to null is kept, as Python's setdefault keeps it", () => {
		const prefs: Record<string, any> = {
			"dom.webgpu.enabled": true,
			[WEBGPU_BLOCKLIST_PREF]: null,
		};
		setWebgpu(prefs, "win", WINDOWS_GPU);

		expect(prefs[WEBGPU_BLOCKLIST_PREF]).toBeNull();
	});

	it("Linux has no navigator.gpu", async () => {
		onHost("win");
		const { options } = await launch({ os: "linux" });

		expect(webgpu(options)).toEqual([false, false]);
	});

	it.for([
		[["Apple", "Apple M1, or similar"] as Gpu, true],
		["intel" as const, false],
	] as const)("macOS has navigator.gpu on Apple Silicon only (%j)", async ([
		pinned,
		exposed,
	], { skip }) => {
		const gpu = pinned === "intel" ? intelMacGpu() : pinned;
		if (!gpu) return skip("the model records no Intel Mac GPU for Firefox 150");
		onHost();
		const { options } = await launch({ os: "macos", webgl_config: gpu });

		expect(webgpu(options)).toEqual([exposed, exposed]);
	});
});

function browserOnHost(hostOs: "lin" | null = "lin") {
	const calls: { script?: string } = {};
	const browser = {
		version: () => "150.0.2",
		newContext: async () => ({
			addInitScript: async (script: string) => {
				calls.script = script;
			},
		}),
		_camoucatHostIdentity: hostOs,
	};
	return { browser: browser as any, calls };
}

describe.skipIf(!MODEL.ok)("contexts of a browser on the host", () => {
	it("a context claims the host OS and no GPU", async () => {
		const { browser, calls } = browserOnHost();
		await NewContext(browser);

		expect(calls.script).toContain('setNavigatorPlatform("Linux');
		expect(calls.script).not.toContain("setWebGLRenderer");
		expect(calls.script).not.toContain("setWebGLVendor");
	});

	it("another OS throws", async () => {
		const { browser } = browserOnHost();
		await expect(NewContext(browser, { os: "windows" })).rejects.toThrow(
			"canvas_noise: true",
		);
	});

	it("without canvas noise, is the OS the browser launched as", async () => {
		for (const [launchedAs, says] of [
			["linux", "Linux"],
			["windows", "Win32"],
			["macos", "MacIntel"],
		]) {
			const { browser, calls } = browserOnHost(null);
			browser._camoucatLaunchOs = launchedAs;
			await NewContext(browser);
			expect(calls.script).toContain(`setNavigatorPlatform("${says}`);
		}
	});

	it("another OS than the launch's needs Pro, or accepting the leaks", async () => {
		for (const hostOs of ["lin", null] as const) {
			const { browser } = browserOnHost(hostOs);
			browser._camoucatLaunchOs = "linux";
			for (const options of [
				{ os: "windows" },
				{ preset: { navigator: { platform: "Win32" } } },
				{
					os: "windows",
					preset: { navigator: { platform: "Linux x86_64" } },
				},
			])
				await expect(NewContext(browser, options)).rejects.toThrow(
					"only supported with Camoucat Pro",
				);
		}
		const accepted = browserOnHost(null);
		accepted.browser._camoucatLaunchOs = "linux";
		await NewContext(accepted.browser, {
			os: "windows",
			i_know_what_im_doing: true,
		});
		expect(accepted.calls.script).toContain('setNavigatorPlatform("Win32');

		const pro = browserOnHost(null);
		utils.markLaunchOs(
			pro.browser,
			{
				env: {
					CAMOU_LEASE_FILE: "/lease",
					CAMOU_CONFIG_1: JSON.stringify({
						"navigator.userAgent":
							"Mozilla/5.0 (X11; Linux x86_64; rv:150.0) Gecko/20100101 Firefox/150.0",
					}),
				},
			},
			undefined,
		);
		await NewContext(pro.browser, { os: "windows" });
		expect(pro.calls.script).toContain('setNavigatorPlatform("Win32');
	});

	it("a preset with a GPU throws", async () => {
		const { browser } = browserOnHost();
		const preset = {
			navigator: { platform: "Linux x86_64" },
			webgl: { unmaskedVendor: OTHER_GPU[0], unmaskedRenderer: OTHER_GPU[1] },
		};
		await expect(NewContext(browser, { preset })).rejects.toThrow(
			"canvas_noise: true",
		);
	});

	it("a context of a noised browser draws a GPU", async () => {
		const { browser, calls } = browserOnHost(null);
		await NewContext(browser);

		expect(calls.script).toMatch(/setWebGLRenderer\("[^"]+"\)/);
	});
});

describe("hostIdentity", () => {
	const identity = (noised: boolean, canvasNoise: boolean | undefined) => {
		const prefs: Record<string, any> = {};
		if (noised)
			prefs[BASELINE_OVERRIDES_PREF] = CANVAS_PLACEHOLDER_TARGETS.join(",");
		deps.hostOsKey = () => "lin";
		return utils.hostIdentity(
			{
				executablePath: "/nonexistent/camoucat",
				headless: true,
				env: {},
				firefoxUserPrefs: prefs,
			},
			canvasNoise,
		);
	};

	it("a browser without noise records the host", () => {
		expect(identity(false, undefined)).toBe("lin");
	});

	it("a noised browser records nothing", () => {
		expect(identity(true, undefined)).toBeNull();
	});

	it.each([
		false,
		true,
	])("a caller's explicit choice (%s) records nothing", (canvasNoise) => {
		expect(identity(false, canvasNoise)).toBeNull();
	});
});
