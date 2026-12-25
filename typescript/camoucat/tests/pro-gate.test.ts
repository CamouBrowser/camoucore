/**
 * Camoucat Pro before it opens: every Pro option and a Pro build need a Pro
 * key, and without one they stop with the waitlist message, before anything is
 * downloaded or asked of an API. A launch that asks for nothing Pro reads no
 * key and calls no one, and `farm_gpu: false` (this machine's own GPU) asks
 * for nothing Pro. Pro supports an identity of this machine's OS, or Windows
 * from Linux or Windows; any other launches all the same, with a warning, rendered
 * here as a standard build renders it. Twin of
 * python/camoucat/tests/test_pro_gate.py.
 */
import * as fs from "node:fs";
import type { AddressInfo } from "node:net";
import * as path from "node:path";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";
import {
	BUNDLE,
	HOME,
	quietly,
	restoreDeps,
	SCRATCH,
	stubHost,
	utils,
} from "./launch-host.js";
import { BUILD_HASH, FakeApi, KEY } from "./pro-api.js";

const { recordWarnings } = await import("../src/warnings.js");

const pro = await import("../src/pro.js");
const { ProNotLaunched, CamoucatNotInstalled } = await import(
	"../src/exceptions.js"
);
const { OS_NAME } = await import("../src/paths.js");
const modelReady = (await import("./fpgen-setup.js")).MODEL.ok;

const WAITLIST =
	"We will be launching soon! Please join the waitlist here: camoubrowser.com";

const PRO_OPTIONS: Record<string, unknown> = {
	profile: "shop-account-1",
	warm_plan: "standard",
	managed: true,
	farm_gpu: true,
	pool_profile: "prf_00000000-0000-0000-0000-000000000000",
};

const VARIABLES = [
	"XDG_CONFIG_HOME",
	"XDG_RUNTIME_DIR",
	"CAMOUCAT_PRO_API",
	"CAMOUCAT_PRO_KEY",
	"CAMOUFOX_PRO_API",
	"CAMOUFOX_PRO_KEY",
	"CAMOUCAT_EXECUTABLE_PATH",
	"CAMOU_LEASE_FILE",
];
const SAVED = Object.fromEntries(
	VARIABLES.map((name) => [name, process.env[name]]),
);

let api: FakeApi;

beforeAll(() => {
	for (const name of ["XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"]) {
		process.env[name] = path.join(SCRATCH, `gate-${name.toLowerCase()}`);
	}
});

beforeEach(async () => {
	for (const name of ["XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"]) {
		const dir = process.env[name] as string;
		fs.rmSync(dir, { recursive: true, force: true });
		fs.mkdirSync(dir, { recursive: true });
	}
	for (const name of VARIABLES.slice(2)) delete process.env[name];
	api = new FakeApi();
	await new Promise<void>((resolve) =>
		api.server.listen(0, "127.0.0.1", resolve),
	);
	const { port } = api.server.address() as AddressInfo;
	process.env[pro.API_ENV] = `http://127.0.0.1:${port}`;
});

afterEach(async () => {
	await pro.releaseAll();
	restoreDeps();
	vi.restoreAllMocks();
	await new Promise((resolve) => api.server.close(resolve));
});

afterAll(() => {
	for (const [name, value] of Object.entries(SAVED)) {
		if (value === undefined) delete process.env[name];
		else process.env[name] = value;
	}
});

/** A copy of the test bundle, made a Pro build when asked; its executable. */
function build(proBuild: boolean): string {
	const dir = fs.mkdtempSync(path.join(SCRATCH, "gate-"));
	fs.cpSync(BUNDLE, dir, { recursive: true });
	if (proBuild) {
		fs.writeFileSync(
			path.join(dir, "pro-build.json"),
			JSON.stringify({
				build_hash: BUILD_HASH,
				version: "156.0.1-pro.1",
				target: "linux-x86_64",
			}),
		);
	}
	return path.join(dir, "camoucat-bin");
}

function launch(executable: string, options: Record<string, unknown> = {}) {
	stubHost();
	return quietly(() =>
		utils.launchOptions({
			env: { HOME },
			executable_path: executable,
			os: "windows",
			headless: true,
			i_know_what_im_doing: true,
			...options,
		}),
	);
}

/** No browser is installed, and every step that downloads or writes fails. */
function nothingInstalled() {
	utils.utilsDeps.launchPath = (() => {
		throw new CamoucatNotInstalled();
	}) as any;
	return [
		"ensureCamoucatInstalled",
		"installedVerStr",
		"ensureBrowserProfileDir",
	].map((name) =>
		vi.spyOn(utils.utilsDeps, name as never).mockImplementation(() => {
			throw new Error("downloaded");
		}),
	);
}

it("the waitlist message is the one people are shown", () => {
	expect(pro.WAITLIST).toBe(WAITLIST);
});

// ── without a key ───────────────────────────────────────────────────────────

it.each(
	Object.keys(PRO_OPTIONS),
)("%s without a key names itself and the waitlist, before any download", async (option) => {
	const spies = nothingInstalled();
	const refused = await utils
		.launchOptions({ headless: true, [option]: PRO_OPTIONS[option] })
		.catch((e: unknown) => e);
	expect(refused).toBeInstanceOf(ProNotLaunched);
	const message = String((refused as Error).message);
	expect(message.startsWith(`${option} needs a Camoucat Pro key`)).toBe(true);
	expect(message.endsWith(WAITLIST)).toBe(true);
	expect(message).toContain("CAMOUCAT_PRO_KEY");
	expect(message).toContain("camoucat login");
	for (const spy of spies) expect(spy).not.toHaveBeenCalled();
	expect(api.requests).toEqual([]);
});

it.runIf(modelReady)("no managed proxy asks for nothing", async () => {
	await launch(build(false), { managed: false });
	expect(api.requests).toEqual([]);
});

it.runIf(modelReady)(
	"rendering on this machine's GPU needs no key",
	async () => {
		// A stored key others can read is refused when it is read: this launch
		// never gets that far.
		fs.chmodSync(pro.storeKey(KEY), 0o644);
		const options = await launch(build(false), { farm_gpu: false });
		expect(pro.RENDER_LOCAL_PREF in options.firefoxUserPrefs).toBe(false);
		expect(api.requests).toEqual([]);
	},
);

it("a Pro build without a key names the build and the waitlist", async () => {
	const exe = build(true);
	const refused = await launch(exe).catch((e: unknown) => e);
	expect(refused).toBeInstanceOf(ProNotLaunched);
	expect(String((refused as Error).message)).toBe(
		`The Camoucat Pro build at ${exe} needs a Camoucat Pro key, and none was ` +
			"given (pro_key or CAMOUCAT_PRO_KEY) or stored by `camoucat login`. " +
			WAITLIST,
	);
	expect(api.requests).toEqual([]);
});

it.runIf(modelReady)(
	"a launch that asks for nothing Pro reads no stored key",
	async () => {
		// A stored key others can read is refused when it is read: a plain launch
		// never gets that far.
		const file = pro.storeKey(KEY);
		fs.chmodSync(file, 0o644);
		expect(() => pro.storedKey()).toThrow("chmod 600");
		const options = await launch(build(false));
		expect(pro.LEASE_FILE_ENV in options.env).toBe(false);
		expect(api.requests).toEqual([]);
	},
);

describe.runIf(modelReady)("any key opens the gate", () => {
	it.each([
		"argument",
		"environment",
		"stored",
		"stored under the old name",
		"the old name's variable",
	])("%s", async (source) => {
		const options: Record<string, unknown> = { farm_gpu: false };
		if (source === "argument") options.pro_key = KEY;
		else if (source === "environment") process.env.CAMOUCAT_PRO_KEY = KEY;
		else if (source === "the old name's variable")
			process.env.CAMOUFOX_PRO_KEY = KEY;
		else if (source === "stored") pro.storeKey(KEY);
		else {
			// A sign-in made before the rename, in the camoufox config folder.
			const old = path.join(
				process.env.XDG_CONFIG_HOME as string,
				"camoufox",
				"pro-credentials.json",
			);
			fs.mkdirSync(path.dirname(old), { recursive: true });
			fs.writeFileSync(old, JSON.stringify({ api_key: KEY }), {
				mode: 0o600,
			});
			expect(pro.credentialPath()).toBe(old);
		}
		const launched = await launch(build(true), options);
		const [mint] = api.calls("/api/v1/leases");
		expect(mint.auth).toBe(`Bearer ${KEY}`);
		expect(launched.env[pro.LEASE_FILE_ENV]).toBeTruthy();
	});
});

it("a new sign-in is stored under the launcher's own name", () => {
	expect(pro.credentialPath()).toBe(
		path.join(
			process.env.XDG_CONFIG_HOME as string,
			"camoucat",
			"pro-credentials.json",
		),
	);
});

it("names its variables under the launcher's name", () => {
	expect([pro.API_ENV, pro.KEY_ENV, pro.PROFILE_WAIT_ENV]).toEqual([
		"CAMOUCAT_PRO_API",
		"CAMOUCAT_PRO_KEY",
		"CAMOUCAT_PRO_PROFILE_WAIT",
	]);
});

// ── what the launcher calls itself ──────────────────────────────────────────

it.runIf(modelReady)("signs in and mints as camoucat", async () => {
	process.env.CAMOUCAT_PRO_KEY = KEY;
	await launch(build(true));
	const [mint] = api.calls("/api/v1/leases");
	expect(mint.body.client).toMatch(/^camoucat-js\/\d\S*$/);
	expect(pro.clientName()).toMatch(/^camoucat-js\/\d\S*$/);
	expect(pro.clientName()).not.toContain("camoufox");
});

it("starts the device flow as camoucat", async () => {
	api.script("/api/v1/device/start", [
		400,
		{ error: "invalid_request", message: "stop here" },
	]);
	await expect(pro.login(() => undefined)).rejects.toThrow("stop here");
	const [start] = api.calls("/api/v1/device/start");
	expect(start.body).toEqual({ client: pro.clientName() });
});

// ── the identity's OS ───────────────────────────────────────────────────────

const SUPPORTED: Record<string, string[]> = {
	lin: ["lin", "win"],
	mac: ["mac"],
	win: ["win"],
};

const UNSUPPORTED = "Camoucat Pro does not support";

describe.each(Object.keys(SUPPORTED))("on a %s host", (host) => {
	it.each(["lin", "mac", "win"])("a %s identity", async (identity) => {
		const supported = SUPPORTED[host].includes(identity);
		expect(pro.identitySupported(identity, host as any)).toBe(supported);
		const { result, warnings } = await recordWarnings(() =>
			pro.warnIdentityOs(identity, host as any),
		);
		expect(result).toBe(supported);
		const leaks = warnings.filter((w) => w.category === "LeakWarning");
		if (supported) expect(leaks).toEqual([]);
		else {
			expect(leaks).toHaveLength(1);
			expect(leaks[0].message).toContain(UNSUPPORTED);
			expect(leaks[0].message).toContain("no render farm");
		}
	});
});

it("a machine draws from the OSes Pro supports there", () => {
	expect(pro.identityOses("mac")).toEqual(["macos"]);
	expect(pro.identityOses("lin")).toEqual(["linux", "windows"]);
	expect(pro.identityOses("win")).toEqual(["windows"]);
});

it.runIf(modelReady && OS_NAME === "lin")(
	"a cross-OS identity launches with a warning, rendered here",
	async () => {
		process.env.CAMOUCAT_PRO_KEY = KEY;
		stubHost();
		const { result, error, warnings } = await recordWarnings(() =>
			utils.launchOptions({
				env: { HOME },
				executable_path: build(true),
				os: "macos",
				headless: true,
				i_know_what_im_doing: false,
			}),
		);
		expect(error).toBeUndefined();
		expect(warnings.some((w) => w.message.includes(UNSUPPORTED))).toBe(true);
		const [mint] = api.calls("/api/v1/leases");
		expect(mint.body.os).toBe("macos");
		// No farm: drawn here, as a standard build draws it.
		expect(mint.body.gpu).toBe(false);
		const options = result as Record<string, any>;
		expect(options.firefoxUserPrefs[pro.RENDER_LOCAL_PREF]).toBe(true);
		expect(pro.RENDER_FILE_ENV in options.env).toBe(false);
	},
);

it.runIf(modelReady && OS_NAME === "lin")(
	"a cross-OS warning is silenced like any leak warning",
	async () => {
		process.env.CAMOUCAT_PRO_KEY = KEY;
		stubHost();
		const { error, warnings } = await recordWarnings(() =>
			utils.launchOptions({
				env: { HOME },
				executable_path: build(true),
				os: "macos",
				headless: true,
				i_know_what_im_doing: true,
			}),
		);
		expect(error).toBeUndefined();
		expect(warnings.some((w) => w.message.includes(UNSUPPORTED))).toBe(false);
	},
);

it.runIf(modelReady && OS_NAME === "lin")(
	"an unnamed OS is drawn from the ones Pro supports here",
	async () => {
		process.env.CAMOUCAT_PRO_KEY = KEY;
		for (let i = 0; i < 6; i++) {
			await launch(build(true), { os: undefined, farm_gpu: false });
			await pro.releaseAll();
		}
		const oses = new Set(
			api.calls("/api/v1/leases").map((call) => call.body.os),
		);
		for (const os of oses) expect(["linux", "windows"]).toContain(os);
	},
);

// ── where a Pro launch renders ──────────────────────────────────────────────

it("an unset farm_gpu uses the farm only for a Windows identity from Linux", () => {
	const farm: string[] = [];
	for (const host of ["lin", "mac", "win"] as const)
		for (const identity of ["lin", "mac", "win"])
			if (pro.farmByDefault(identity, host))
				farm.push(`${identity} on ${host}`);
	expect(farm).toEqual(["win on lin"]);
});

it("farm_gpu: true is refused on a Mac only", () => {
	expect(() => pro.checkFarmGpu(true, "mac")).toThrow(
		"not available from a Mac",
	);
	for (const host of ["lin", "win"] as const)
		expect(() => pro.checkFarmGpu(true, host)).not.toThrow();
	for (const value of [false, undefined])
		expect(() => pro.checkFarmGpu(value, "mac")).not.toThrow();
});

describe.runIf(modelReady && OS_NAME === "lin")(
	"farm_gpu left out, on Linux",
	() => {
		beforeEach(() => {
			process.env.CAMOUCAT_PRO_KEY = KEY;
		});

		it("a Windows identity asks for the farm", async () => {
			const options = await launch(build(true), { os: "windows" });
			expect("gpu" in api.calls("/api/v1/leases")[0].body).toBe(false);
			expect(pro.RENDER_LOCAL_PREF in options.firefoxUserPrefs).toBe(false);
		});

		it("a Linux identity renders here", async () => {
			const options = await launch(build(true), { os: "linux" });
			expect(api.calls("/api/v1/leases")[0].body.gpu).toBe(false);
			expect(options.firefoxUserPrefs[pro.RENDER_LOCAL_PREF]).toBe(true);
		});
	},
);

it.runIf(modelReady)("farm_gpu: true needs a Pro build", async () => {
	process.env.CAMOUCAT_PRO_KEY = KEY;
	await expect(launch(build(false), { farm_gpu: true })).rejects.toThrow(
		"farm_gpu: true needs a Camoucat Pro build",
	);
});

// ── rendering on this machine ───────────────────────────────────────────────

describe.runIf(modelReady)("farm_gpu: false", () => {
	beforeEach(() => {
		process.env.CAMOUCAT_PRO_KEY = KEY;
	});

	it("renders here and tells the build", async () => {
		const options = await launch(build(true), { farm_gpu: false });
		expect(pro.RENDER_LOCAL_PREF).toBe("camoufox.pro.render_local");
		expect(options.firefoxUserPrefs[pro.RENDER_LOCAL_PREF]).toBe(true);
		expect(api.calls("/api/v1/leases")[0].body.gpu).toBe(false);
	});

	it("leaves the caller's own render_local pref", async () => {
		const options = await launch(build(true), {
			farm_gpu: false,
			firefox_user_prefs: { [pro.RENDER_LOCAL_PREF]: false },
		});
		expect(options.firefoxUserPrefs[pro.RENDER_LOCAL_PREF]).toBe(false);
	});

	it.runIf(OS_NAME === "lin")("is not set on a farm launch", async () => {
		const options = await launch(build(true));
		expect(pro.RENDER_LOCAL_PREF in options.firefoxUserPrefs).toBe(false);
	});
});

// ── a server ────────────────────────────────────────────────────────────────

it("a server refuses a profile it cannot serve", async () => {
	const { launchServer } = await import("../src/server.js");
	await expect(
		launchServer({ profile: "shop-account-1" } as any),
	).rejects.toThrow("does not support 'profile'");
});
