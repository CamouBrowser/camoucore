/**
 * Tests for gpudisplay.ts (headless="virtual-gpu") that need no GPU and go
 * through this launcher: the launch's display, environment and prefs, the
 * identity's GPU probe, and the server kept or failed on the GPU proof. The
 * display, and a launch kept or failed on the GPU proof, are camoucore's
 * (core/tests/gpudisplay.test.ts).
 *
 * Twin of python/camoucat/tests/test_gpudisplay.py. The real display is
 * gpu-display.test.ts.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { HOME, quietly, restoreDeps, stubHost, utils } from "./launch-host.js";

const { GpuSoftwareFallback } = await import("../src/exceptions.js");
const { recordWarnings } = await import("../src/warnings.js");
const gpudisplay = await import("../src/gpudisplay.js");
const { GPU_PREFS, GpuDisplay, PROBE_PAGE } = gpudisplay;
type GpuDevice = import("../src/gpudisplay.js").GpuDevice;
const { hostGpu } = await import("../src/host_rendering.js");
const { firefox } = await import("playwright-core");

const deps = utils.utilsDeps;

const NVIDIA: GpuDevice = {
	pciAddress: "0000:01:00.0",
	renderNode: "/dev/dri/renderD129",
	cardNode: "/dev/dri/card1",
	vendorId: "0x10de",
	deviceId: "0x2c02",
	kernelDriver: "nvidia",
	nvidiaNode: "/dev/nvidia0",
	bootVga: false,
};
afterEach(() => {
	restoreDeps();
	vi.restoreAllMocks();
	vi.unstubAllEnvs();
});

describe("the launch", () => {
	function started() {
		deps.selectGpu = () => NVIDIA;
		vi.spyOn(GpuDisplay.prototype, "get").mockResolvedValue(":77");
	}

	it("points the launch at the display, with the GPU prefs", async () => {
		started();
		const options: Record<string, any> = {
			gpu: "01:00.0",
			firefox_user_prefs: { "gfx.webrender.all": false },
		};
		const [display, headless] = await utils.startVirtualDisplay(
			"virtual-gpu",
			false,
			options,
		);
		expect(display).toBeInstanceOf(GpuDisplay);
		expect((display as any).requireGpu).toBe(true);
		expect(headless).toBe(false);
		expect(options).toEqual({
			virtual_display: ":77",
			// The caller's prefs win.
			firefox_user_prefs: { ...GPU_PREFS, "gfx.webrender.all": false },
		});
	});

	it("only warns with require_gpu: false", async () => {
		started();
		const [display] = await utils.startVirtualDisplay("virtual-gpu", false, {
			require_gpu: false,
		} as any);
		expect((display as any).requireGpu).toBe(false);
	});

	it.each([
		"gpu",
		"require_gpu",
	])("refuses %s without virtual-gpu", async (option) => {
		await expect(
			utils.startVirtualDisplay("virtual", false, { [option]: "0" } as any),
		).rejects.toThrow(/virtual-gpu/);
	});

	it("gives the browser X11 settings but no GPU overrides", async () => {
		started();
		stubHost();
		const options: Record<string, any> = { gpu: "0" };
		await utils.startVirtualDisplay("virtual-gpu", false, options);
		const launched = await quietly(() =>
			utils.launchOptions({
				...options,
				env: { HOME },
				headless: false,
				i_know_what_im_doing: true,
			}),
		);
		expect(launched.env.DISPLAY).toBe(":77");
		const overrides = Object.keys(launched.env).filter((key) =>
			/^(MESA_|__GLX_|LIBGL_|DRI_PRIME|__NV_)/.test(key),
		);
		expect(overrides).toEqual([]);
	});

	it("probes the identity's GPU on the GPU display, with its prefs", async () => {
		// The identity claims the GPU Firefox reports on the GPU display, not
		// the one the desktop renders on.
		started();
		stubHost();
		deps.hostOsKey = () => "lin";
		const probes: any[] = [];
		deps.hostGpu = async (_exe, _headless, env, prefs) => {
			probes.push([
				env.DISPLAY,
				Object.fromEntries(Object.keys(GPU_PREFS).map((k) => [k, prefs[k]])),
			]);
			return ["NVIDIA Corporation", "NVIDIA GeForce GTX 980, or similar"];
		};
		const options: Record<string, any> = { gpu: "0" };
		await utils.startVirtualDisplay("virtual-gpu", false, options);
		await quietly(() =>
			utils.launchOptions({
				...options,
				os: "linux",
				env: { HOME },
				headless: false,
				i_know_what_im_doing: true,
			}),
		);
		expect(probes).toEqual([[":77", GPU_PREFS]]);
	});

	it("reads the probe with the launch's rendering prefs only", () => {
		const launch = vi
			.spyOn(firefox, "launch")
			.mockImplementation(() => new Promise(() => undefined));
		hostGpu(
			"/x/camoucat",
			false,
			{ DISPLAY: ":77" },
			{ ...GPU_PREFS, "intl.locale.requested": "en-US" },
		);
		expect(launch.mock.calls[0][0]?.firefoxUserPrefs).toEqual({
			...GPU_PREFS,
			"webgl.force-enabled": true,
		});
	});
});

class FakePage {
	url: string | null = null;
	closed = false;
	async goto(url: string) {
		this.url = url;
	}
	async close() {
		this.closed = true;
	}
}

class FakeBrowser {
	page = new FakePage();
	closed = false;
	async newPage() {
		return this.page;
	}
	async close() {
		this.closed = true;
	}
}

describe("the server", () => {
	// The served browser has no page of its own, so the check connects to the
	// endpoint and draws in a page there.
	async function serve(rendered: boolean) {
		stubHost();
		deps.selectGpu = () => NVIDIA;
		vi.spyOn(GpuDisplay.prototype, "get").mockResolvedValue(":77");
		vi.spyOn(GpuDisplay.prototype, "waitForGpu").mockResolvedValue(rendered);
		const kill = vi
			.spyOn(GpuDisplay.prototype, "kill")
			.mockImplementation(() => {});
		const server = {
			closed: false,
			wsEndpoint: () => "ws://localhost:4242/abc",
			on: () => server,
			async close() {
				server.closed = true;
			},
		};
		vi.spyOn(firefox, "launchServer").mockResolvedValue(server as any);
		const browser = new FakeBrowser();
		const connect = vi
			.spyOn(firefox, "connect")
			.mockResolvedValue(browser as any);
		const { launchServer } = await import("../src/server.js");
		const result = quietly(() =>
			launchServer({
				headless: "virtual-gpu",
				env: { HOME },
				i_know_what_im_doing: true,
			}),
		);
		return { result, server, browser, connect, kill };
	}

	it("checks the GPU on its endpoint", async () => {
		const { result, server, browser, connect } = await serve(true);
		expect(await result).toBe(server);
		expect(connect).toHaveBeenCalledWith("ws://localhost:4242/abc");
		expect(browser.page.url).toBe(PROBE_PAGE);
		expect(browser.closed).toBe(true);
		expect(server.closed).toBe(false);
	});

	it("closes a server whose browser renders in software", async () => {
		const { result, server, kill } = await serve(false);
		await expect(result).rejects.toThrow(GpuSoftwareFallback);
		expect(server.closed).toBe(true);
		expect(kill).toHaveBeenCalled();
	});
});

describe("headless=true on Linux with no display draws with a GPU, as a desktop does", () => {
	function linux(node: string | null = "/dev/dri/renderD129") {
		deps.hostOsKey = () => "lin";
		const picked: unknown[] = [];
		deps.headlessRenderNode = (gpu) => {
			picked.push(gpu);
			return node;
		};
		return picked;
	}

	it("hands the named card to the browser", async () => {
		const picked = linux();
		const options: Record<string, any> = {
			gpu: "01:00.0",
			env: { HOME: "/home/u" },
		};
		const [display, headless] = await utils.startVirtualDisplay(
			true,
			false,
			options,
		);
		expect([display, headless, picked]).toEqual([null, true, ["01:00.0"]]);
		expect(options).toEqual({
			env: {
				HOME: "/home/u",
				[utils.HEADLESS_RENDER_NODE_ENV]: "/dev/dri/renderD129",
			},
		});
	});

	it("software sets nothing", async () => {
		linux(null);
		const options: Record<string, any> = { gpu: "software", env: {} };
		await utils.startVirtualDisplay(true, false, options);
		expect(options).toEqual({ env: {} });
	});

	it.each([
		{ DISPLAY: ":0" },
		{ WAYLAND_DISPLAY: "wayland-0" },
	])("does not draw through the desktop's display (%o)", async (display) => {
		linux();
		const env = { ...display };
		const options: Record<string, any> = { env };
		await utils.startVirtualDisplay(true, false, options);
		expect(options).toEqual({
			env: { [utils.HEADLESS_RENDER_NODE_ENV]: "/dev/dri/renderD129" },
		});
		expect(env).toEqual(display); // the caller's object is theirs
	});

	it("other hosts are left alone", async () => {
		const picked = linux();
		deps.hostOsKey = () => "win";
		const options: Record<string, any> = { env: {} };
		await utils.startVirtualDisplay(true, false, options);
		expect(picked).toEqual([]);
		expect(options).toEqual({ env: {} });
	});

	it("refuses require_gpu", async () => {
		linux();
		await expect(
			utils.startVirtualDisplay(true, false, {
				require_gpu: true,
				env: {},
			} as any),
		).rejects.toThrow(/require_gpu/);
	});
});

describe("the virtual displays' deprecation", () => {
	const PREF = 'defaultPref("layers.gpu-process.allow-headless", true);';

	it.each([
		["a build with native headless", PREF, true, 1],
		["an older build", "", true, 0],
		["a caller's own display", PREF, false, 0],
	])("%s", async (_name, cfg, started, count) => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), "camoucat-cfg-"));
		onTestFinished(() => fs.rmSync(dir, { recursive: true }));
		fs.writeFileSync(path.join(dir, "camoucat.cfg"), cfg);
		const { warnings: caught } = await recordWarnings(() =>
			utils.warnIfVirtualDisplayDeprecated(
				started ? ({} as any) : null,
				path.join(dir, "camoucat-bin"),
			),
		);
		expect(caught.map((w: any) => w.category)).toEqual(
			Array(count).fill("FutureWarning"),
		);
	});
});
