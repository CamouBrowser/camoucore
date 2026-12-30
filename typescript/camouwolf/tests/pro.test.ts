/**
 * A Camouwolf Pro build's launch: its lease, and the GPU it names, are held
 * before the browser exists. Twin of python/camouwolf/tests/test_pro.py. The
 * Pro API stands in for fetch, answering in the server's own shapes, and the
 * browser type for Playwright's: nothing here reaches the network or starts a
 * process.
 */
import { randomBytes, randomUUID } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proTiming } from "../../core/src/launcher/pro.js";
import { MODEL } from "./fpgen-setup.js";
import {
	BUNDLE_EXE,
	configOf,
	PRO_EXE,
	quietly,
	restoreDeps,
	SCRATCH,
	stubHost,
	utils,
} from "./launch-host.js";

const { PRO } = await import("../src/pro.js");
const { NewBrowser, NewContext } = await import("../src/sync_api.js");
const { SERVER } = await import("../src/server.js");
const { GpuDisplay } = await import("../src/gpudisplay.js");
const { chromeGpus } = await import("../src/webgl.js");

const KEY = `cfp_live_${"k".repeat(43)}`;
const RENDER_TOKEN = "a-render-token";
// Two GPUs the farm serves, and one it does not.
const NVIDIA = (MODEL.ok ? [...chromeGpus("win")] : [])
	.filter(([vendor]) => vendor.includes("NVIDIA"))
	.sort(([, a], [, b]) => (a < b ? -1 : 1));
const SERVED = NVIDIA.slice(0, 2);
const OTHER = NVIDIA[2];
const MAC_UA =
	"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36";
const WIN_UA = MAC_UA.replace(
	"Macintosh; Intel Mac OS X 10_15_7",
	"Windows NT 10.0; Win64; x64",
);

function tokenFor(leaseId: string): string {
	const u64 = (n: number) => {
		const b = Buffer.alloc(8);
		b.writeBigUInt64BE(BigInt(n));
		return b;
	};
	const raw = Buffer.concat([
		Buffer.from([1, 0]),
		Buffer.from(leaseId.replaceAll("-", ""), "hex"),
		u64(42),
		Buffer.alloc(16),
		Buffer.alloc(32, 0xab),
		u64(1_800_000_000),
		u64(1_800_001_800),
		Buffer.from([0, 1]),
		randomBytes(64),
	]);
	return `cfl1_${raw.toString("base64url")}`;
}

/** The order of everything a launch did, and the last body each route was sent. */
let events: string[];
let bodies: Record<string, any>;
let served: string[];
let refuse: Record<string, [number, any]>;
let gpu: (persona: [string, string]) => any;
let heartbeatS: number;

const farmGpu = ([, renderer]: [string, string]) => ({
	mode: "farm",
	renderer,
	prefs: {},
	render: {
		endpoint: "wss://render.example",
		token: RENDER_TOKEN,
		expires_at: 4102444800,
	},
});

function answer(name: string, body: any): any {
	if (name === "/api/v1/gpus") return { os: "windows", renderers: served };
	if (name === "/api/v1/leases") {
		const id = randomUUID();
		return {
			lease_id: `lse_${id}`,
			server_time: new Date().toISOString(),
			token: tokenFor(id),
			limits: { heartbeat_s: heartbeatS },
			host: { fidelity: "native" },
			gpu: body.gpu === false ? null : gpu(body.persona),
			notices: [],
		};
	}
	return { released: true };
}

const TIMING = { ...proTiming };
const runtime = path.join(SCRATCH, "runtime");

beforeEach(() => {
	events = [];
	bodies = {};
	served = SERVED.map(([, renderer]) => renderer);
	refuse = {};
	gpu = farmGpu;
	heartbeatS = 60;
	stubHost("lin");
	// A probe starts a browser on this machine's own card.
	utils.utilsDeps.hostGpu = async () => {
		throw new Error("the host GPU was probed");
	};
	const draw = utils.utilsDeps.generateFingerprint;
	utils.utilsDeps.generateFingerprint = (...args) => {
		events.push("draw");
		return draw(...args);
	};
	vi.stubEnv("CAMOUWOLF_PRO_KEY", KEY);
	vi.stubEnv("XDG_RUNTIME_DIR", runtime);
	Object.assign(proTiming, { mintRetryS: [] });
	vi.stubGlobal("fetch", async (url: string, init: any) => {
		const route = new URL(url).pathname;
		const name = /\/(release|heartbeat)$/.exec(route)?.[1] ?? route;
		expect(init.headers.Authorization).toBe(`Bearer ${KEY}`);
		const body = init.body ? JSON.parse(init.body) : null;
		events.push(`${init.method} ${name}`);
		bodies[name] = body;
		const [status, json] = refuse[name] ?? [200, answer(name, body)];
		return new Response(JSON.stringify(json), { status });
	});
});

afterEach(async () => {
	await PRO.releaseAll();
	restoreDeps();
	Object.assign(proTiming, TIMING);
	vi.unstubAllGlobals();
	vi.unstubAllEnvs();
	vi.restoreAllMocks();
});

const options = (extra: Record<string, any> = {}): any => ({
	executable_path: PRO_EXE,
	headless: true,
	exclude_addons: ["UBO"],
	i_know_what_im_doing: true,
	...extra,
});
const launchOptions = (extra: Record<string, any> = {}) =>
	quietly(() => utils.launchOptions(options(extra)));

function claimed(launch: Record<string, any>): [string, string] {
	const config = configOf(launch);
	return [config["webGl:vendor"], config["webGl:renderer"]];
}

class FakeBrowser {
	handlers: Record<string, () => void> = {};
	contexts = 0;
	identities: any[] = [];
	pro?: { leaseId: string };
	on(event: string, handler: () => void) {
		this.handlers[event] = handler;
	}
	async close() {}
	async newContext() {
		this.contexts += 1;
		return { pages: () => [], on() {} };
	}
	async newBrowserCDPSession() {
		return {
			send: async (method: string, params?: any) => {
				if (method === "Target.getBrowserContexts") {
					return {
						browserContextIds: Array.from({ length: this.contexts }, (_, i) =>
							String(i),
						),
					};
				}
				this.identities.push(JSON.parse(params.identity));
				return {};
			},
			detach: async () => undefined,
		};
	}
}

/** Playwright's chromium, recording what is on disk when the browser would start. */
function fakeChromium(error?: Error) {
	const fake = {
		browser: new FakeBrowser(),
		options: {} as Record<string, any>,
		files: {} as Record<string, [string, number]>,
		launch: async (launched: Record<string, any>) => {
			events.push("browser");
			fake.options = launched;
			for (const name of ["CAMOU_LEASE_FILE", "CAMOUWOLF_RENDER_FILE"]) {
				const file = launched.env[name];
				fake.files[name] = [
					fs.readFileSync(file, "utf-8"),
					fs.statSync(file).mode & 0o777,
				];
			}
			if (error) throw error;
			return fake.browser;
		},
		launchPersistentContext: (_dir: string, launched: Record<string, any>) =>
			fake.launch(launched),
	};
	return fake;
}

const start = (chromium: any, extra: Record<string, any> = {}): Promise<any> =>
	quietly(() => NewBrowser(chromium, options(extra)));

describe.skipIf(!MODEL.ok)("before the browser exists", () => {
	it.each([
		false,
		true,
	])("the GPU and the lease are settled (persistent: %s)", async (persistent_context) => {
		const chromium = fakeChromium();
		await start(chromium, { persistent_context });

		expect(events).toEqual([
			"GET /api/v1/gpus",
			"draw",
			"POST /api/v1/leases",
			"browser",
		]);
		const mint = bodies["/api/v1/leases"];
		expect(claimed(chromium.options)).toEqual(mint.persona);
		expect(served).toContain(mint.persona[1]);
		expect(mint.os).toBe("windows");
		expect(mint.client).toMatch(/^camouwolf-js\//);
		expect(utils.launchOs(chromium.options)).toBe("windows");

		const [lease, leaseMode] = chromium.files.CAMOU_LEASE_FILE;
		const [render, renderMode] = chromium.files.CAMOUWOLF_RENDER_FILE;
		expect([leaseMode, renderMode]).toEqual([0o600, 0o600]);
		expect(JSON.parse(lease).os).toBe("windows");
		expect(JSON.parse(render)).toEqual(farmGpu(mint.persona).render);
	});

	it("no secret is in the options but the files", async () => {
		const printed: string[] = [];
		utils.utilsDeps.print = (line) => printed.push(line);
		const launch = await launchOptions({ debug: true });
		const { token } = JSON.parse(
			fs.readFileSync(launch.env.CAMOU_LEASE_FILE, "utf-8"),
		);
		for (const secret of [KEY, RENDER_TOKEN, token])
			expect(JSON.stringify([launch, printed])).not.toContain(secret);
	});

	it("your own GPU is claimed when the farm serves it", async () => {
		const launch = await launchOptions({ webgl_config: SERVED[0] });
		expect(claimed(launch)).toEqual(SERVED[0]);
		expect(bodies["/api/v1/leases"].persona).toEqual(SERVED[0]);
	});

	it("a lease file left in the environment is not used", async () => {
		utils.utilsDeps.environ = () => ({
			CAMOU_LEASE_FILE: "/run/stale.json",
			CAMOUWOLF_RENDER_FILE: "/run/stale.json",
		});
		const { env } = await launchOptions();
		expect(fs.existsSync(env.CAMOU_LEASE_FILE)).toBe(true);
		expect(fs.existsSync(env.CAMOUWOLF_RENDER_FILE)).toBe(true);
	});
});

describe.skipIf(!MODEL.ok)("nothing less will do", () => {
	it.each([
		[{ rendering: "host" }, /render farm/],
		[{ rendering: "spoofed" }, /render farm/],
		[{ passthrough: true }, /render farm/],
		[{ os: "linux" }, /Windows identity/],
		[{ os: "macos" }, /Windows identity/],
		[{ os: ["windows", "linux"] }, /Windows identity/],
		[{ config: { "navigator.userAgent": MAC_UA } }, /Windows identity/],
		[{ fingerprint: { navigator: { userAgent: MAC_UA } } }, /Windows identity/],
	])("%j is refused before any request", async (extra, says) => {
		await expect(launchOptions(extra)).rejects.toThrow(says);
		expect(events).toEqual([]);
	});

	it("another host is refused before any request", async () => {
		utils.utilsDeps.osName = () => "win";
		await expect(launchOptions()).rejects.toThrow(/Linux machine/);
		expect(events).toEqual([]);
	});

	it("a display on this machine's GPU is refused before any request", async () => {
		await expect(
			launchOptions({
				headless: false,
				virtual_display: Object.create(GpuDisplay.prototype),
			}),
		).rejects.toThrow("headless='virtual-gpu'");
		expect(events).toEqual([]);
	});

	it("no key is refused before any request", async () => {
		vi.stubEnv("CAMOUWOLF_PRO_KEY", "");
		await expect(launchOptions()).rejects.toMatchObject({
			name: "NotSignedIn",
			message: "Camouwolf Pro needs a key: set CAMOUWOLF_PRO_KEY.",
		});
		expect(events).toEqual([]);
	});

	it.each([
		[[]],
		[["ANGLE (NVIDIA, a card nobody recorded, D3D11)"]],
	])("a farm serving %j is no launch", async (renderers) => {
		served = renderers;
		await expect(launchOptions()).rejects.toMatchObject({
			name: "GpuUnavailable",
		});
		expect(events).toEqual(["GET /api/v1/gpus"]);
	});

	it.each([
		"webgl_config",
		"preset",
		"config",
		"fingerprint",
	])("your own GPU the farm does not serve is refused here (%s)", async (how) => {
		const [vendor, renderer] = OTHER;
		const named: Record<string, any> = {
			webgl_config: { webgl_config: OTHER },
			preset: {
				fingerprint_preset: {
					navigator: { userAgent: WIN_UA },
					webgl: { unmaskedVendor: vendor, unmaskedRenderer: renderer },
				},
			},
			config: {
				config: { "webGl:vendor": vendor, "webGl:renderer": renderer },
			},
			fingerprint: {
				fingerprint: await utils.drawFingerprint("windows", null, null, OTHER),
			},
		}[how] as Record<string, any>;
		const error: Error = await launchOptions(named).then(
			() => expect.fail("launched"),
			(e) => e,
		);
		for (const name of [renderer, ...served])
			expect(error.message).toContain(name);
		expect(events).not.toContain("POST /api/v1/leases");
	});

	it("a refused lease is no launch", async () => {
		refuse["/api/v1/leases"] = [
			503,
			{ error: "gpu_unavailable", message: "No GPU is free." },
		];
		await expect(start(fakeChromium())).rejects.toMatchObject({
			name: "GpuUnavailable",
			message: "No GPU is free.",
		});
		expect(events).not.toContain("browser");
	});

	it.each<[string, (persona: [string, string]) => any]>([
		["no section", () => null],
		["no document", ([, renderer]) => ({ renderer, render: null })],
		[
			"another GPU",
			() => ({ renderer: OTHER[1], render: { token: RENDER_TOKEN } }),
		],
	])("a lease with %s is given back", async (_, grants) => {
		gpu = grants;
		await expect(start(fakeChromium())).rejects.toMatchObject({
			name: "GpuUnavailable",
		});
		expect(events.at(-1)).toBe("POST release");
		expect(fs.readdirSync(path.join(runtime, "camouwolf-pro"))).toEqual([]);
	});

	it("a standard build still says Pro is not out", async () => {
		const refusal = { name: "ProNotAvailable" };
		await expect(
			launchOptions({ rendering: "pro", executable_path: BUNDLE_EXE }),
		).rejects.toMatchObject(refusal);
		// Nor is a standard build downloaded only to say it.
		utils.utilsDeps.getActivePath = () => null;
		utils.utilsDeps.ensureCamouwolfInstalled = async () =>
			expect.fail("a browser was fetched");
		await expect(
			launchOptions({ rendering: "pro", executable_path: undefined }),
		).rejects.toMatchObject(refusal);
		expect(events).toEqual([]);
	});
});

describe.skipIf(!MODEL.ok)("while the browser runs, and after", () => {
	it.each([
		false,
		true,
	])("the lease is given back when the browser closes (persistent: %s)", async (persistent_context) => {
		const chromium = fakeChromium();
		const browser = await start(chromium, { persistent_context });
		expect(browser.pro.leaseId).toMatch(/^lse_/);
		chromium.browser.handlers[persistent_context ? "close" : "disconnected"]();
		await vi.waitFor(() => expect(events).toContain("POST release"));
		expect(bodies.release).toEqual({ reason: "clean_exit" });
	});

	it("the lease is given back when the launch fails", async () => {
		await expect(
			start(fakeChromium(new Error("no such library"))),
		).rejects.toThrow("no such library");
		expect(events.at(-1)).toBe("POST release");
		expect(PRO.LIVE.size).toBe(0);
	});

	it("a lease the browser refuses is a typed error", async () => {
		const error = new Error(
			"Target closed\ncamoufox-pro: lease refused (render_version)\n",
		);
		await expect(start(fakeChromium(error))).rejects.toMatchObject({
			name: "LeaseRefused",
			reason: "render_version",
		});
		expect(events.at(-1)).toBe("POST release");
	});

	it("a lease minted for a running browser asks for no GPU", async () => {
		heartbeatS = 0.05;
		refuse.heartbeat = [404, { error: "lease_not_found", message: "gone" }];
		const { env } = await launchOptions();
		const render = fs.readFileSync(env.CAMOUWOLF_RENDER_FILE, "utf-8");
		await vi.waitFor(() =>
			expect(
				events.filter((event) => event === "POST /api/v1/leases").length,
			).toBeGreaterThan(1),
		);
		expect(bodies["/api/v1/leases"].gpu).toBe(false);
		expect(fs.readFileSync(env.CAMOUWOLF_RENDER_FILE, "utf-8")).toBe(render);
	});

	it("options launch one browser", async () => {
		const from_options = await launchOptions();
		await start(fakeChromium(), { from_options });
		await expect(start(fakeChromium(), { from_options })).rejects.toThrow(
			/already held by another browser/,
		);
		expect(events).not.toContain("POST release");
	});

	it("a server takes the lease of the browser it serves", async () => {
		const launch = await launchOptions();
		const lease = await SERVER.hooks.claim?.(launch, null as any);
		expect((lease as any).path).toBe(launch.env.CAMOU_LEASE_FILE);
	});
});

describe.skipIf(!MODEL.ok)("a context of the browser", () => {
	it.each([
		undefined,
		false,
	])("claims the launch's GPU (canvas_noise: %s)", async (canvas_noise) => {
		const chromium = fakeChromium();
		const browser = await start(chromium, { canvas_noise, locale: "en-US" });
		for (let i = 0; i < 3; i++)
			await quietly(() => NewContext(browser, { i_know_what_im_doing: true }));
		expect(chromium.browser.identities).toHaveLength(3);
		for (const identity of chromium.browser.identities)
			expect([identity["webGl:vendor"], identity["webGl:renderer"]]).toEqual(
				claimed(chromium.options),
			);
	});

	it.each([
		"webgl_config",
		"fingerprint",
		"config",
	])("on another GPU is refused (%s)", async (how) => {
		const chromium = fakeChromium();
		const browser = await start(chromium, {
			webgl_config: SERVED[0],
			locale: "en-US",
		});
		const another: Record<string, any> = {
			webgl_config: SERVED[1],
			fingerprint: await utils.drawFingerprint(
				"windows",
				null,
				null,
				SERVED[1],
			),
			config: { "webGl:renderer": SERVED[1][1] },
		};
		await expect(
			quietly(() =>
				NewContext(browser, {
					i_know_what_im_doing: true,
					[how]: another[how],
				}),
			),
		).rejects.toThrow(SERVED[0][1]);
		expect(chromium.browser.contexts).toBe(0);
	});
});
