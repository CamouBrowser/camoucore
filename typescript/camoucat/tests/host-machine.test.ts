/**
 * This machine's class on every Camoucat Pro mint (SPEC-PROFILES § 13.3), read
 * without a browser. Twin of python/camoucat/tests/test_host_machine.py.
 */
import * as fs from "node:fs";
import type { AddressInfo } from "node:net";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
	BUNDLE,
	HOME,
	quietly,
	restoreDeps,
	SCRATCH,
	stubHost,
	utils,
} from "./launch-host.js";
import { BUILD, FakeApi, KEY } from "./pro-api.js";

const hostMachine = await import("../src/host_machine.js");
const pro = await import("../src/pro.js");
const { GpuDisplay } = await import("../src/gpudisplay.js");
const { VirtualDisplay } = await import("../../core/src/virtdisplay.js");
const modelReady = (await import("./fpgen-setup.js")).MODEL.ok;
type GpuDevice = import("../src/gpudisplay.js").GpuDevice;

const FIELDS = ["arch", "cores", "gpu", "memory_gb", "os", "screen"];

/** system_profiler SPDisplaysDataType -json on an Apple silicon Mac with a Retina panel and a 1080p monitor. */
const MAC_DISPLAYS = [
	{
		_name: "Apple M4 Max",
		sppci_model: "Apple M4 Max",
		spdisplays_ndrvs: [
			{
				_name: "DELL U2424HE",
				_spdisplays_pixels: "1920 x 1080",
				_spdisplays_resolution: "1920 x 1080 @ 120.00Hz",
			},
			{
				_name: "Color LCD",
				_spdisplays_pixels: "3456 x 2234",
				_spdisplays_resolution: "1728 x 1117 @ 120.00Hz",
				spdisplays_main: "spdisplays_yes",
			},
		],
	},
];

const ORIGINAL = { ...hostMachine.hostMachineDeps };
afterEach(() => {
	Object.assign(hostMachine.hostMachineDeps, ORIGINAL);
	hostMachine.forgetHostMachine();
	restoreDeps();
	utils.DISPLAY_SIZES.clear();
	vi.restoreAllMocks();
});

describe("the machine class", () => {
	it("is the six fields and no key", () => {
		const machine = hostMachine.machineClass([1920, 1080, 1]);
		expect(Object.keys(machine ?? {}).sort()).toEqual(FIELDS);
		expect(["linux", "macos", "windows"]).toContain(machine?.os);
		expect(["x86_64", "arm64"]).toContain(machine?.arch);
		expect(machine?.cores).toBeGreaterThan(0);
		expect(machine?.memory_gb).toBeGreaterThan(0);
	});

	it("writes a whole scale as an integer and keeps a fraction", () => {
		expect(
			JSON.stringify(hostMachine.machineClass([1728, 1117, 2.0])?.screen),
		).toBe("[1728,1117,2]");
		expect(hostMachine.machineClass([1280, 720, 1.5])?.screen).toEqual([
			1280, 720, 1.5,
		]);
	});

	it.each([
		[[0, 1080, 1]],
		[[1920, 1080, 0]],
		[[1920, 1080, 9]],
	])("is null for a screen out of range: %o", (screen) => {
		expect(hostMachine.machineClass(screen)).toBeNull();
	});

	it.each([
		["aarch64", "arm64"],
		["arm64", "arm64"],
		["x64", "x86_64"],
		["AMD64", "x86_64"],
	])("names %s as the server keys it", (machine, arch) => {
		expect(hostMachine.arch(machine)).toBe(arch);
	});
});

describe("the GPU and the screen", () => {
	it("come from system_profiler on a Mac", () => {
		expect(hostMachine.macGpu(MAC_DISPLAYS)).toBe("Apple M4 Max");
		expect(hostMachine.macMainDisplay(MAC_DISPLAYS)).toEqual([1728, 1117, 2]);
	});

	it("name the boot GPU from pci.ids on Linux", () => {
		const root = fs.mkdtempSync(path.join(SCRATCH, "sysfs-"));
		for (const [address, vendor, device, boot] of [
			["0000:01:00.0", "0x10de", "0x2c02", "0"],
			["0000:70:00.0", "0x1002", "0x13c0", "1"],
		]) {
			fs.mkdirSync(path.join(root, address));
			for (const [name, value] of [
				["class", "0x030000"],
				["vendor", vendor],
				["device", device],
				["boot_vga", boot],
			])
				fs.writeFileSync(path.join(root, address, name), `${value}\n`);
		}
		const ids = path.join(root, "pci.ids");
		fs.writeFileSync(
			ids,
			"# comment\n1002  Advanced Micro Devices, Inc. [AMD/ATI]\n\t13c0  Granite Ridge [Radeon Graphics]\n" +
				"\t\t1043 13c0  a subsystem\n10de  NVIDIA Corporation\n\t2c02  GB203 [GeForce RTX 5080]\n",
		);
		hostMachine.hostMachineDeps.pciIds = [ids];
		expect(hostMachine.linuxGpu(root)).toBe("Granite Ridge [Radeon Graphics]");
		fs.writeFileSync(path.join(root, "0000:70:00.0", "boot_vga"), "0\n");
		hostMachine.hostMachineDeps.run = () => {
			throw new Error("no nvidia-smi");
		};
		expect(hostMachine.linuxGpu(root)).toBe("GB203 [GeForce RTX 5080]");
	});

	it("name an NVIDIA card as nvidia-smi names it", () => {
		hostMachine.hostMachineDeps.run = () =>
			"00000000:01:00.0, NVIDIA GeForce RTX 5080\n00000000:02:00.0, Other\n";
		expect(hostMachine.nvidiaName("0000:01:00.0")).toBe(
			"NVIDIA GeForce RTX 5080",
		);
	});

	it("present the virtual display's screen, then headless, then the monitor", () => {
		utils.DISPLAY_SIZES.set(":77", [1920, 1080]);
		expect(utils.presentedScreen(false, ":77", {})).toEqual([1920, 1080, 1]);
		expect(utils.presentedScreen(true, undefined, {})).toEqual([1366, 768, 1]);
		expect(
			utils.presentedScreen(true, undefined, {
				MOZ_HEADLESS_WIDTH: "1600",
				MOZ_HEADLESS_HEIGHT: "900",
			}),
		).toEqual([1600, 900, 1]);
		utils.utilsDeps.primaryDisplay = () => [2560, 1440, 1.25];
		expect(utils.presentedScreen(false, undefined, {})).toEqual([
			2560, 1440, 1.25,
		]);
	});

	it("names the options a host profile draws hardware for", () => {
		expect(
			utils.hostOverrides({
				screen: undefined,
				webgl_config: ["a", "b"],
				cpu: null,
				canvas_noise: false,
			}),
		).toEqual(["webgl_config"]);
		expect(utils.hostOverrides({ canvas_noise: true })).toEqual([
			"canvas_noise",
		]);
	});
});

describe("every mint", () => {
	let api: InstanceType<typeof FakeApi>;
	const SAVED = process.env[pro.API_ENV];
	beforeEach(async () => {
		api = new FakeApi();
		await new Promise<void>((resolve) =>
			api.server.listen(0, "127.0.0.1", resolve),
		);
		const { port } = api.server.address() as AddressInfo;
		process.env[pro.API_ENV] = `http://127.0.0.1:${port}`;
	});
	afterEach(async () => {
		await pro.releaseAll();
		if (SAVED === undefined) delete process.env[pro.API_ENV];
		else process.env[pro.API_ENV] = SAVED;
		await new Promise((resolve) => api.server.close(resolve));
	});

	it("carries this machine's class, and none it could not read", async () => {
		const machine = hostMachine.machineClass([1366, 768, 1]);
		await pro.acquire(BUILD, "win", KEY, {}, machine);
		await pro.acquire(BUILD, "win", KEY, {}, null);
		const [first, second] = api.requests
			.filter((r) => r.path === "/api/v1/leases")
			.map((r) => r.body.host.capability.host);
		expect(first.machine).toEqual(machine);
		expect("key" in first.machine).toBe(false);
		expect("machine" in second).toBe(false);
	});
});

// ── the card the launch draws on ────────────────────────────────────────────

const BOOT = "0000:00:02.0";
const RTX_5060 = "0000:01:00.0";
const RTX_5090 = "0000:41:00.0";
const SMI =
	"00000000:01:00.0, NVIDIA GeForce RTX 5060\n00000000:41:00.0, NVIDIA GeForce RTX 5090\n";

const card = (
	pciAddress: string,
	node: string,
	vendorId = "0x10de",
	bootVga = false,
): GpuDevice => ({
	pciAddress,
	renderNode: `/dev/dri/${node}`,
	cardNode: null,
	vendorId,
	deviceId: "0x2d05",
	kernelDriver: vendorId === "0x10de" ? "nvidia" : "i915",
	nvidiaNode: null,
	bootVga,
});

describe("the card the launch draws on", () => {
	/** A Linux machine that booted on its Intel GPU and has an RTX 5060 and an RTX 5090. */
	const gpus = [
		card(BOOT, "renderD128", "0x8086", true),
		card(RTX_5060, "renderD129"),
		card(RTX_5090, "renderD130"),
	];
	/** The environment of the last launch mintedGpu built. */
	let launchedEnv: Record<string, any> | undefined;
	beforeEach(() => {
		const root = fs.mkdtempSync(path.join(SCRATCH, "pci-"));
		for (const gpu of gpus) {
			const dir = path.join(root, gpu.pciAddress);
			fs.mkdirSync(dir);
			for (const [name, value] of [
				["class", "0x030000"],
				["vendor", gpu.vendorId],
				["device", gpu.deviceId],
				["boot_vga", gpu.bootVga ? "1" : "0"],
			])
				fs.writeFileSync(path.join(dir, name), `${value}\n`);
		}
		const ids = path.join(root, "pci.ids");
		fs.writeFileSync(ids, "8086  Intel Corporation\n\t2d05  Boot Graphics\n");
		hostMachine.forgetHostMachine();
		Object.assign(hostMachine.hostMachineDeps, {
			pciIds: [ids],
			sysfs: root,
			run: () => SMI,
		});
		const deps = utils.utilsDeps as Record<string, any>;
		deps.hostOsKey = () => "lin";
		deps.enumerateGpus = () => gpus;
		deps.selectGpu = (selector: string) =>
			gpus.find((gpu) => gpu.pciAddress.includes(selector));
		deps.headlessRenderNode = (selector?: string) =>
			selector === "software"
				? null
				: gpus.find((gpu) => gpu.pciAddress.includes(selector ?? BOOT))
						?.renderNode;
		vi.spyOn(GpuDisplay.prototype, "get").mockResolvedValue(":77");
		vi.spyOn(VirtualDisplay.prototype, "get").mockResolvedValue(":77");
	});

	/**
	 * The GPU the mint of a launch with these options names. `drawsHeadless`:
	 * the build draws headless on a GPU.
	 */
	async function mintedGpu(
		headless: any,
		options: Record<string, any> = {},
		drawsHeadless = true,
	) {
		const kwargs: Record<string, any> = { env: { HOME }, ...options };
		const [, launched] = await utils.startVirtualDisplay(
			headless,
			false,
			kwargs,
		);
		stubHost();
		const dir = fs.mkdtempSync(path.join(SCRATCH, "build-"));
		fs.cpSync(BUNDLE, dir, { recursive: true });
		fs.writeFileSync(path.join(dir, "pro-build.json"), JSON.stringify(BUILD));
		fs.writeFileSync(
			path.join(dir, "camoucat.cfg"),
			drawsHeadless
				? 'defaultPref("layers.gpu-process.allow-headless", true);\n'
				: "// older build\n",
		);
		const api = new FakeApi();
		await new Promise<void>((resolve) =>
			api.server.listen(0, "127.0.0.1", resolve),
		);
		const saved = process.env[pro.API_ENV];
		const { port } = api.server.address() as AddressInfo;
		process.env[pro.API_ENV] = `http://127.0.0.1:${port}`;
		launchedEnv = undefined;
		try {
			const launchedWith: any = await quietly(() =>
				utils.launchOptions({
					...kwargs,
					executable_path: path.join(dir, "camoucat-bin"),
					os: "linux",
					headless: launched,
					farm_gpu: false,
					pro_key: KEY,
					i_know_what_im_doing: true,
				}),
			);
			launchedEnv = launchedWith.env;
			return api.requests.filter((r) => r.path === "/api/v1/leases").at(-1)
				?.body.host.capability.host.machine.gpu;
		} finally {
			await pro.releaseAll();
			if (saved === undefined) delete process.env[pro.API_ENV];
			else process.env[pro.API_ENV] = saved;
			await new Promise((resolve) => api.server.close(resolve));
		}
	}

	it.runIf(process.platform === "linux" && modelReady).each([
		[true, RTX_5060, "NVIDIA GeForce RTX 5060"],
		[true, RTX_5090, "NVIDIA GeForce RTX 5090"],
		["virtual-gpu", RTX_5060, "NVIDIA GeForce RTX 5060"],
		["virtual-gpu", RTX_5090, "NVIDIA GeForce RTX 5090"],
	])(
		"is named by the class: headless %s on %s",
		async (headless, gpu, name) => {
			expect(await mintedGpu(headless, { gpu })).toBe(name);
		},
	);

	it.runIf(process.platform === "linux" && modelReady)(
		"is the boot one when the launch picks none",
		async () => {
			expect(await mintedGpu(true)).toBe("Boot Graphics");
			expect(await mintedGpu(true, { env: { HOME, DISPLAY: ":0" } })).toBe(
				"Boot Graphics",
			);
			// A display number an earlier launch's card had, now Xvfb's.
			await mintedGpu("virtual-gpu", { gpu: RTX_5090 });
			expect(await mintedGpu("virtual")).toBe("software");
		},
	);

	it.runIf(process.platform === "linux" && modelReady).each([
		["Xvfb", "virtual", {}, true],
		['gpu: "software"', true, { gpu: "software" }, true],
		// A build from before headless drew on a GPU ignores the card it is handed.
		["an older build", true, {}, false],
		["an older build handed a card", true, { gpu: RTX_5090 }, false],
	])("is software for %s", async (_, headless, options, drawsHeadless) => {
		expect(await mintedGpu(headless, options, drawsHeadless)).toBe("software");
		// The browser reads an empty name as none; launchOptions picked the boot card here.
		if ((options as any).gpu === "software")
			expect(launchedEnv?.[utils.HEADLESS_RENDER_NODE_ENV]).toBeFalsy();
	});

	it.runIf(process.platform === "linux" && modelReady)(
		"is software for a display-less headless launch with no GPU",
		async () => {
			(utils.utilsDeps as Record<string, any>).headlessRenderNode = () => null;
			expect(await mintedGpu(true)).toBe("software");
		},
	);

	it.runIf(process.platform === "linux")(
		"is software on a machine with no GPU",
		() => {
			hostMachine.hostMachineDeps.sysfs = fs.mkdtempSync(
				path.join(SCRATCH, "empty-"),
			);
			expect(hostMachine.machineClass([1920, 1080, 1])?.gpu).toBe("software");
		},
	);

	it.runIf(process.platform === "linux" && modelReady)(
		"is the primary one on a display the launcher did not start",
		async () => {
			expect(await mintedGpu(false, { virtual_display: ":55" })).toBe(
				"Boot Graphics",
			);
			expect(await mintedGpu(false, { env: { HOME, DISPLAY: ":0" } })).toBe(
				"Boot Graphics",
			);
		},
	);

	it.runIf(process.platform === "linux" && modelReady).each([
		["mac", true],
		["mac", false],
		["win", true],
		["win", false],
	])("is named on a headless %s host", async (host, drawsHeadless) => {
		(utils.utilsDeps as Record<string, any>).hostOsKey = () => host;
		expect(await mintedGpu(true, {}, drawsHeadless)).toBe("Boot Graphics");
	});
});

describe("a profile's virtual display", () => {
	it("is a common screen, whether or not the launch says it is a host profile", async () => {
		vi.spyOn(VirtualDisplay.prototype, "get").mockResolvedValue(":78");
		const [display] = await utils.startVirtualDisplay("virtual", false, {
			profile: "studio-01",
		});
		expect(display?.size).toEqual([1920, 1080]);
		expect(utils.presentedScreen(false, ":78", {})).toEqual([1920, 1080, 1]);
		const [plain] = await utils.startVirtualDisplay("virtual", false, {});
		expect(plain?.size).toEqual([1, 1]);
	});
});
