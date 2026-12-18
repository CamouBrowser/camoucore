/**
 * Tests for core/src/launcher/gpudisplay.ts (headless="virtual-gpu") that need
 * no GPU, for a Firefox and a Chromium launcher: enumeration and selection on a
 * fake sysfs tree, the generated xorg.conf and setup script, the Xorg argv, the
 * display's size, the GPU proof, the GPU-use check, and teardown. What a launch
 * does with the display (its prefs or switches, the identity's probe, the
 * server) is each launcher's gpudisplay.test.ts.
 *
 * Twin of python/core/tests/test_gpudisplay.py.
 */
import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import {
	afterEach,
	beforeEach,
	describe,
	expect,
	it,
	onTestFinished,
	vi,
} from "vitest";
import {
	AmbiguousGpuSelection,
	CannotExecuteXorg,
	GpuNotFound,
	GpuSoftwareFallback,
	NoGpuFound,
	VirtualDisplayError,
} from "../src/exceptions.js";
import {
	busId,
	drewOnGpu,
	drmNodes,
	enumerateGpus,
	GPU_SCREEN,
	type GpuDevice,
	GpuDisplay,
	PROBE_PAGE,
	proveGpu,
	SERVER_FLAGS,
	setupProblems,
	xorgDriver,
} from "../src/launcher/gpudisplay.js";
import { attachVirtualDisplay } from "../src/launcher/utils.js";
import { recordWarnings } from "../src/warnings.js";
import { bind, ENGINES, type TestLauncher } from "./launchers.js";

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
const AMD: GpuDevice = {
	pciAddress: "0000:6f:00.0",
	renderNode: "/dev/dri/renderD128",
	cardNode: "/dev/dri/card0",
	vendorId: "0x1002",
	deviceId: "0x744c",
	kernelDriver: "amdgpu",
	nvidiaNode: null,
	bootVga: false,
};
const AMD_IGPU: GpuDevice = {
	pciAddress: "0000:70:00.0",
	renderNode: "/dev/dri/renderD130",
	cardNode: "/dev/dri/card3",
	vendorId: "0x1002",
	deviceId: "0x13c0",
	kernelDriver: "amdgpu",
	nvidiaNode: null,
	bootVga: true,
};
const HOST = [NVIDIA, AMD, AMD_IGPU];

const scratch: string[] = [];
function tmpdir(): string {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-gpu-test-"));
	scratch.push(dir);
	return dir;
}

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllEnvs();
	for (const dir of scratch.splice(0))
		fs.rmSync(dir, { recursive: true, force: true });
});

/** This machine's layout: the render nodes are numbered in driver load order,
 * so the AMD card is renderD128 though the NVIDIA one has the lower address. */
function fakeHost(): string {
	const root = tmpdir();
	fs.mkdirSync(path.join(root, "dev/dri"), { recursive: true });
	fs.mkdirSync(path.join(root, "sys/class/drm"), { recursive: true });
	const device = (pci: string, vendor: string, id: string, driver: string) => {
		const dir = path.join(root, "sys/devices/pci0000:00", pci);
		fs.mkdirSync(dir, { recursive: true });
		fs.writeFileSync(path.join(dir, "vendor"), `${vendor}\n`);
		fs.writeFileSync(path.join(dir, "device"), `${id}\n`);
		fs.writeFileSync(
			path.join(dir, "uevent"),
			`DRIVER=${driver}\nPCI_SLOT_NAME=${pci}\n`,
		);
		return dir;
	};
	const node = (name: string, dir: string) => {
		fs.writeFileSync(path.join(root, "dev/dri", name), "");
		fs.mkdirSync(path.join(root, "sys/class/drm", name));
		fs.symlinkSync(dir, path.join(root, "sys/class/drm", name, "device"));
	};
	const nvidia = device("0000:01:00.0", "0x10de", "0x2c02", "nvidia");
	const amd = device("0000:6f:00.0", "0x1002", "0x744C", "amdgpu");
	const igpu = device("0000:70:00.0", "0x1002", "0x13c0", "amdgpu");
	node("renderD128", amd);
	node("card0", amd);
	node("renderD129", nvidia);
	node("card1", nvidia);
	node("renderD130", igpu);
	node("card3", igpu);
	// A connector is a card*-named entry that is not a card.
	fs.mkdirSync(path.join(root, "sys/class/drm/card1-DP-1"));
	// A render node with no PCI device cannot be bound by BusID.
	const platform = path.join(root, "sys/devices/platform/vgem");
	fs.mkdirSync(platform, { recursive: true });
	node("renderD131", platform);
	// The firmware booted on the iGPU.
	for (const [dir, boot] of [
		[nvidia, "0"],
		[amd, "0"],
		[igpu, "1"],
	])
		fs.writeFileSync(path.join(dir, "boot_vga"), `${boot}\n`);
	const info = path.join(root, "proc/driver/nvidia/gpus/0000:01:00.0");
	fs.mkdirSync(info, { recursive: true });
	fs.writeFileSync(
		path.join(info, "information"),
		"Model: \t NVIDIA GeForce RTX 5080\nDevice Minor: \t 0\n",
	);
	return root;
}

describe.runIf(process.platform === "linux")("enumeration", () => {
	it("lists PCI GPUs in address order, not render node order", () => {
		expect(enumerateGpus(fakeHost())).toEqual(HOST);
	});

	it("finds no GPUs without /dev/dri", () => {
		expect(enumerateGpus(tmpdir())).toEqual([]);
	});

	// A display-only adapter (ASPEED, QXL) has no render node, and virtio-gpu's is no PCI card's.
	it("finds no GPUs on a server or VM without one", () => {
		const root = tmpdir();
		fs.mkdirSync(path.join(root, "dev/dri"), { recursive: true });
		const pci = path.join(root, "sys/devices/pci0000:00");
		const bmc = path.join(pci, "0000:02:00.0");
		const virtio = path.join(pci, "0000:00:02.0/virtio0");
		for (const [name, dir] of [
			["card0", bmc],
			["card1", virtio],
			["renderD128", virtio],
		]) {
			fs.mkdirSync(dir, { recursive: true });
			fs.writeFileSync(path.join(root, "dev/dri", name), "");
			fs.mkdirSync(path.join(root, "sys/class/drm", name), {
				recursive: true,
			});
			fs.symlinkSync(dir, path.join(root, "sys/class/drm", name, "device"));
		}
		fs.writeFileSync(path.join(bmc, "boot_vga"), "1\n");
		expect(enumerateGpus(root)).toEqual([]);
	});

	// sysfs shows the host's cards in a container that was given none of their nodes.
	it("finds no GPUs in a container without the host's", () => {
		const root = fakeHost();
		for (const node of fs.readdirSync(path.join(root, "dev/dri")))
			fs.rmSync(path.join(root, "dev/dri", node));
		expect(enumerateGpus(root)).toEqual([]);
	});

	it("writes the bus ID in decimal without the domain", () => {
		expect(busId(NVIDIA)).toBe("PCI:1:0:0");
		expect(busId(AMD)).toBe("PCI:111:0:0");
	});

	it("gives NVIDIA its own driver and everything else modesetting", () => {
		expect(xorgDriver(NVIDIA)).toBe("nvidia");
		expect(xorgDriver(AMD)).toBe("modesetting");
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

const AMDGPU_FDINFO = (gfx: number) =>
	`pos:\t0\nflags:\t02100002\ndrm-driver:\tamdgpu\ndrm-client-id:\t5873\n` +
	`drm-total-vram:\t159812 KiB\ndrm-engine-gfx:\t${gfx} ns\n` +
	`drm-engine-compute:\t0 ns\ndrm-engine-capacity-gfx:\t1\n`;

// From the kernel's Xe usage stats documentation.
const XE_FDINFO = (rcs: number) =>
	`pos:\t0\nflags:\t0100002\ndrm-driver:\txe\ndrm-client-id:\t21\n` +
	`drm-cycles-rcs:\t${rcs}\ndrm-total-cycles-rcs:\t7655183225\n` +
	`drm-cycles-bcs:\t0\ndrm-total-cycles-bcs:\t7655183225\n` +
	`drm-engine-capacity-vcs:\t2\n`;

/** A process on `display` that holds `file` open, as a browser holds the GPU. */
async function holding(file: string, display: string): Promise<ChildProcess> {
	const child = spawn(
		process.execPath,
		[
			"-e",
			`require("fs").openSync(${JSON.stringify(file)}, "r"); console.log(1); setTimeout(() => {}, 60000);`,
		],
		{
			env: { ...process.env, DISPLAY: display },
			stdio: ["ignore", "pipe", "ignore"],
		},
	);
	await new Promise((resolve) => child.stdout?.once("data", resolve));
	return child;
}

describe.each(ENGINES)("%s", (name, engine) => {
	let l: TestLauncher;

	beforeEach(() => {
		l = bind(tmpdir(), name, engine);
		for (const key of ["GPU", "GPU_WAIT_S", "VIRTUAL_DISPLAY_SIZE"])
			vi.stubEnv(l.product.envVar(key), undefined);
	});

	describe("headless render node", () => {
		it("a named card wins over the boot card", () => {
			expect(l.virtualGpu.headlessRenderNode("01:00.0", HOST)).toBe(
				"/dev/dri/renderD129",
			);
		});

		it("the environment names the card", () => {
			vi.stubEnv(l.virtualGpu.gpuEnvVar, "6f:00.0");
			expect(l.virtualGpu.headlessRenderNode(undefined, HOST)).toBe(
				"/dev/dri/renderD128",
			);
		});

		it("without a name it is the boot card", () => {
			expect(l.virtualGpu.headlessRenderNode(undefined, HOST)).toBe(
				"/dev/dri/renderD130",
			);
		});

		it("a lone GPU needs no boot flag", () => {
			expect(l.virtualGpu.headlessRenderNode(undefined, [AMD])).toBe(
				AMD.renderNode,
			);
		});

		it("software is Mesa", () => {
			expect(l.virtualGpu.headlessRenderNode("software", HOST)).toBe("");
		});

		it("no GPU is software", () => {
			expect(l.virtualGpu.headlessRenderNode(undefined, [])).toBeNull();
		});

		// An error took down multi-GPU servers whose headless launches had run in software.
		it("several GPUs and no boot card warns and draws in software", async () => {
			const { result, warnings } = await recordWarnings(() =>
				l.virtualGpu.headlessRenderNode(undefined, [NVIDIA, AMD]),
			);
			expect(result).toBe("");
			expect(warnings.map((w) => w.category)).toEqual(["LeakWarning"]);
			for (const part of [
				"2 GPUs",
				l.virtualGpu.gpuEnvVar,
				'gpu: "software"',
				NVIDIA.pciAddress,
				AMD.pciAddress,
			])
				expect(warnings[0].message).toContain(part);
		});

		it("a name matching several GPUs still throws", () => {
			expect(() => l.virtualGpu.headlessRenderNode("amd", HOST)).toThrow(
				AmbiguousGpuSelection,
			);
		});
	});

	describe("selection", () => {
		it.each([
			0,
			"0",
			"renderD129",
			"/dev/dri/renderD129",
			"card1",
			"/dev/dri/card1",
			"01:00.0",
			"0000:01:00.0",
			"10de:2c02",
			"0x10de:0x2c02",
			"nvidia",
			"NVIDIA",
		])("%s names the NVIDIA card", (selector) => {
			expect(l.virtualGpu.selectGpu(selector, HOST)).toEqual(NVIDIA);
		});

		it("a PCI address names the AMD card", () => {
			expect(l.virtualGpu.selectGpu("6f:00.0", HOST)).toEqual(AMD);
		});

		it("the environment names the card when the option does not", () => {
			vi.stubEnv(l.virtualGpu.gpuEnvVar, "6f:00.0");
			expect(l.virtualGpu.selectGpu(undefined, HOST)).toEqual(AMD);
			expect(l.virtualGpu.selectGpu("01:00.0", HOST)).toEqual(NVIDIA);
		});

		it("a lone GPU needs no selector", () => {
			vi.stubEnv(l.virtualGpu.gpuEnvVar, "");
			expect(l.virtualGpu.selectGpu(undefined, [AMD])).toEqual(AMD);
		});

		it("several GPUs and no selector is ambiguous", () => {
			vi.stubEnv(l.virtualGpu.gpuEnvVar, "");
			expect(() => l.virtualGpu.selectGpu(undefined, HOST)).toThrow(
				AmbiguousGpuSelection,
			);
		});

		it("a selector matching two GPUs is ambiguous", () => {
			expect(() => l.virtualGpu.selectGpu("amd", HOST)).toThrow(
				/\[1\][\s\S]*\[2\]/,
			);
		});

		it("a selector matching nothing fails", () => {
			expect(() => l.virtualGpu.selectGpu("intel", HOST)).toThrow(GpuNotFound);
			expect(() => l.virtualGpu.selectGpu(3, HOST)).toThrow(GpuNotFound);
			expect(() => l.virtualGpu.selectGpu("intel", HOST)).toThrow(
				VirtualDisplayError,
			);
		});

		it("no GPUs fails", () => {
			expect(() => l.virtualGpu.selectGpu("0", [])).toThrow(NoGpuFound);
		});
	});

	describe("xorg.conf", () => {
		it("drives NVIDIA offscreen", () => {
			const config = l.virtualGpu.xorgConfig(NVIDIA);
			for (const line of [
				'Option      "AutoAddDevices" "false"',
				'Option      "AutoAddGPU"     "false"',
				'Option      "DontVTSwitch"   "true"',
				'Option      "AllowMouseOpenFail" "true"',
				'Driver      "nvidia"',
				'BusID       "PCI:1:0:0"',
				'Option      "UseDisplayDevice" "None"',
				'Option      "AllowEmptyInitialConfiguration" "true"',
				"HorizSync   5.0 - 1000.0",
				"VertRefresh 5.0 - 200.0",
				"DefaultDepth 24",
				"Virtual 1920 1080",
			])
				expect(config).toContain(line);
		});

		it("drives other cards with modesetting, without the NVIDIA option", () => {
			const config = l.virtualGpu.xorgConfig(AMD);
			expect(config).toContain('Driver      "modesetting"');
			expect(config).toContain('BusID       "PCI:111:0:0"');
			expect(config).not.toContain("UseDisplayDevice");
		});

		it("names no render node, which can change between boots", () => {
			expect(l.virtualGpu.xorgConfig(NVIDIA)).not.toContain("renderD");
		});

		it("is named by PCI address", () => {
			expect(l.virtualGpu.configName(NVIDIA)).toBe(
				`${name}-gpu-0000_01_00_0.conf`,
			);
		});
	});

	describe("the Xorg command", () => {
		function display(gpu: GpuDevice) {
			const d = new l.GpuDisplay(gpu);
			Object.defineProperty(d, "xorgPath", { get: () => "/usr/bin/Xorg" });
			return d as any;
		}

		function configDir(): string {
			const dir = tmpdir();
			const installed = GpuDisplay.configDir;
			GpuDisplay.configDir = dir;
			onTestFinished(() => {
				GpuDisplay.configDir = installed;
			});
			return dir;
		}

		it("names the installed config without root", () => {
			vi.spyOn(process, "getuid").mockReturnValue(1000);
			fs.writeFileSync(
				path.join(configDir(), l.virtualGpu.configName(NVIDIA)),
				l.virtualGpu.xorgConfig(NVIDIA),
			);
			expect(display(NVIDIA).command()).toEqual([
				"/usr/bin/Xorg",
				"-config",
				`${name}-gpu-0000_01_00_0.conf`,
				"-terminate",
				"2",
				"-nolisten",
				"tcp",
				"-sharevts",
				"-novtswitch",
			]);
		});

		it("says how to install a missing config without root", () => {
			vi.spyOn(process, "getuid").mockReturnValue(1000);
			const dir = configDir();
			expect(() => display(NVIDIA).command()).toThrow(CannotExecuteXorg);
			expect(() => display(NVIDIA).command()).toThrow(
				`needs ${dir}/${name}-gpu-0000_01_00_0.conf. Set this machine up with:\n` +
					`  npx ${name} gpu-setup 0000:01:00.0 | sudo sh`,
			);
		});

		it("names the setup command when Xorg is missing", () => {
			vi.spyOn(process, "getuid").mockReturnValue(0);
			const d = new l.GpuDisplay(AMD) as any;
			expect(() => {
				const original = process.env.PATH;
				process.env.PATH = "";
				try {
					return d.xorgPath;
				} finally {
					process.env.PATH = original;
				}
			}).toThrow(
				// As root the script needs no sudo.
				new RegExp(
					`needs the Xorg server\\. Set this machine up with:\n {2}npx ${name} gpu-setup 0000:6f:00\\.0 \\| sh$`,
				),
			);
		});

		it("uses a temporary config and log as root, and removes them", () => {
			vi.spyOn(process, "getuid").mockReturnValue(0);
			const d = display(AMD);
			const command: string[] = d.command();
			const config = command[command.indexOf("-config") + 1];
			const log = command[command.indexOf("-logfile") + 1];
			expect(path.isAbsolute(config)).toBe(true);
			expect(fs.readFileSync(config, "utf-8")).toBe(
				l.virtualGpu.xorgConfig(AMD),
			);
			expect(command.slice(-6)).toEqual([...SERVER_FLAGS]);
			fs.writeFileSync(log, "");
			d.kill();
			expect(fs.existsSync(config) || fs.existsSync(log)).toBe(false);
		});

		it("leaves the server's environment untouched", () => {
			// Xvfb's server is forced onto Mesa's software GLX; this one must not be.
			expect((new l.GpuDisplay(NVIDIA) as any).serverEnv()).toBe(process.env);
		});
	});

	describe("the display's size", () => {
		// The compositor's surface: GPU_SCREEN unless <NAME>_VIRTUAL_DISPLAY_SIZE
		// fixes it, as it fixes an Xvfb display's; a launcher may fit a display
		// whose size is not fixed to the identity before it starts.
		it("is the GPU screen by default, and fits", () => {
			const display = new l.GpuDisplay(NVIDIA);
			expect(display.screen).toBe(GPU_SCREEN);
			expect(display.fixed).toBe(false);
			display.fit(1280, 720);
			expect(display.screen).toBe("1280x720x24");
		});

		it("is fixed by the environment", () => {
			vi.stubEnv(l.product.envVar("VIRTUAL_DISPLAY_SIZE"), "2560x1440");
			const display = new l.GpuDisplay(NVIDIA);
			expect(display.screen).toBe("2560x1440x24");
			expect(display.fixed).toBe(true);
			display.fit(1280, 720);
			expect(display.screen).toBe("2560x1440x24");
		});
	});

	describe("the GPU proof", () => {
		// proveGpu draws in a page and checks the display; what the launch does on
		// a failure (closing the browser, the display) is each launcher's.
		it("passes a browser that drew on the GPU", async () => {
			const display = new l.GpuDisplay(NVIDIA);
			vi.spyOn(display, "waitForGpu").mockResolvedValue(true);
			const browser = new FakeBrowser();
			await proveGpu(browser, display);
			expect(browser.page.url).toBe(PROBE_PAGE);
			expect(browser.page.closed).toBe(true);
			expect(browser.closed).toBe(false);
		});

		it("fails a browser in software, naming the engine", async () => {
			const display = new l.GpuDisplay(NVIDIA);
			vi.spyOn(display, "waitForGpu").mockResolvedValue(false);
			const browser = new FakeBrowser();
			await expect(proveGpu(browser, display)).rejects.toThrow(
				`${engine.title} may have blocklisted the driver`,
			);
			await expect(proveGpu(browser, display)).rejects.toThrow(
				GpuSoftwareFallback,
			);
			expect(browser.page.closed).toBe(true);
		});

		it("warns instead with require_gpu: false", async () => {
			const display = new l.GpuDisplay(NVIDIA, false, false);
			vi.spyOn(display, "waitForGpu").mockResolvedValue(false);
			const { warnings: caught } = await recordWarnings(() =>
				proveGpu(new FakeBrowser(), display),
			);
			expect(
				caught.some(
					(w) => w.category === "LeakWarning" && w.message.includes("software"),
				),
			).toBe(true);
		});

		it("waits as long as <NAME>_GPU_WAIT_S says", async () => {
			const display = new l.GpuDisplay(NVIDIA);
			vi.spyOn(display, "usesGpu").mockReturnValue(false);
			vi.stubEnv(l.virtualGpu.gpuWaitEnvVar, "0.3");
			const start = Date.now();
			expect(await display.waitForGpu()).toBe(false);
			expect(Date.now() - start).toBeLessThan(5000);
		});
	});
	describe("the launch's display", () => {
		// attachVirtualDisplay ties the display to the browser's close, and on a
		// GPU display keeps the browser only if it rendered on the GPU.
		it("keeps a browser that rendered on the GPU", async () => {
			const display = new l.GpuDisplay(NVIDIA);
			vi.spyOn(display, "waitForGpu").mockResolvedValue(true);
			const browser = new FakeBrowser();
			expect(await attachVirtualDisplay(browser, display)).toBe(browser);
			expect(browser.page.url).toBe(PROBE_PAGE);
			expect(browser.page.closed).toBe(true);
			expect(browser.closed).toBe(false);
		});

		it("closes a browser in software, and the display with it, and fails the launch", async () => {
			const display = new l.GpuDisplay(NVIDIA);
			vi.spyOn(display, "waitForGpu").mockResolvedValue(false);
			const kill = vi.spyOn(display, "kill").mockImplementation(() => {});
			const browser = new FakeBrowser();
			await expect(attachVirtualDisplay(browser, display)).rejects.toThrow(
				GpuSoftwareFallback,
			);
			expect(browser.closed).toBe(true);
			expect(kill).toHaveBeenCalled();
		});
	});

	describe("setting a machine up", () => {
		function xwrapper(contents: string, wrapperExists = true): string {
			vi.spyOn(process, "getuid").mockReturnValue(1000);
			const dir = tmpdir();
			const config = path.join(dir, "Xwrapper.config");
			fs.writeFileSync(config, contents);
			const wrapper = path.join(dir, "Xorg.wrap");
			if (wrapperExists) fs.writeFileSync(wrapper, "");
			const saved = [
				GpuDisplay.xwrapperConfig,
				GpuDisplay.xorgWrappers,
			] as const;
			GpuDisplay.xwrapperConfig = config;
			GpuDisplay.xorgWrappers = [wrapper];
			onTestFinished(() => {
				[GpuDisplay.xwrapperConfig, GpuDisplay.xorgWrappers] = saved;
			});
			return config;
		}
		const fail = (message: string) =>
			(new l.GpuDisplay(AMD) as any).error(message) as Error;

		it("names a stock wrapper's settings and the fix", () => {
			// What Debian and Ubuntu ship.
			const config = xwrapper("# Xwrapper.config\nallowed_users=console\n");
			const error = fail("Xorg exited (1) right after starting.");
			expect(error).toBeInstanceOf(CannotExecuteXorg);
			expect(error.message).toContain(
				`${config} has allowed_users=console, needs allowed_users=anybody`,
			);
			expect(error.message).toContain(
				`${config} has needs_root_rights=unset, needs needs_root_rights=yes`,
			);
			expect(
				error.message.endsWith(`npx ${name} gpu-setup 0000:6f:00.0 | sudo sh`),
			).toBe(true);
		});

		it("names a missing wrapper", () => {
			xwrapper("allowed_users=anybody\nneeds_root_rights=yes\n", false);
			expect(setupProblems()).toEqual([
				`no setuid Xorg.wrap (${GpuDisplay.xorgWrappers[0]})`,
			]);
		});

		it("adds nothing on a machine that is set up, or as root", () => {
			xwrapper("allowed_users = anybody\nneeds_root_rights = yes\n");
			expect(fail("Xorg exited (1).").message).toBe("Xorg exited (1).");
			xwrapper("allowed_users=console\n");
			vi.spyOn(process, "getuid").mockReturnValue(0);
			expect(fail("Xorg exited (1).").message).toBe("Xorg exited (1).");
		});

		it.each([
			["nvidia", NVIDIA],
			["amd", AMD],
		] as const)("prints a valid sh script for %s", (_, gpu) => {
			const script = l.virtualGpu.setupScript(gpu);
			const marker = `${name.toUpperCase()}_XORG_CONF`;
			expect(() =>
				execFileSync("sh", ["-n"], { input: script, stdio: "pipe" }),
			).not.toThrow();
			const config = path.join(
				GpuDisplay.configDir,
				l.virtualGpu.configName(gpu),
			);
			expect(script).toContain(
				`cat > ${config} <<'${marker}'\n${l.virtualGpu.xorgConfig(gpu)}${marker}\n`,
			);
			expect(script).toContain(
				"printf 'allowed_users=anybody\\nneeds_root_rights=yes\\n'",
			);
			expect(script.includes("nvidia_drv.so")).toBe(gpu === NVIDIA);
		});
	});
	describe.runIf(process.platform === "linux")("GPU use", () => {
		// Rendering is read from what the kernel accounts to the browser, never
		// from the renderer string, which the identity spoofs.
		it("counts engine time on the render node as rendering", () => {
			expect(drewOnGpu(AMDGPU_FDINFO(39907610))).toBe(true);
		});

		it("counts xe's busy cycles, not its total cycles", () => {
			// xe reports cycles only; its total-cycles line grows on an idle client too.
			expect(drewOnGpu(XE_FDINFO(28257900))).toBe(true);
			expect(drewOnGpu(XE_FDINFO(0))).toBe(false);
		});

		it("reads engine work from both of the card's DRM nodes", () => {
			// On an RX 7900 XTX, a second launch from one process drew through
			// /dev/dri/card0 and left renderD128 idle.
			const amd = {
				...NVIDIA,
				renderNode: "/dev/dri/renderD128",
				cardNode: "/dev/dri/card0",
			};
			expect(drmNodes(amd)).toEqual(["/dev/dri/renderD128", "/dev/dri/card0"]);
			expect(drmNodes({ ...amd, cardNode: null })).toEqual([
				"/dev/dri/renderD128",
			]);
		});

		it("does not count an idle render node", () => {
			// Firefox opens it for DMABuf in software too; the capacity line is not time.
			expect(drewOnGpu(AMDGPU_FDINFO(0))).toBe(false);
			expect(drewOnGpu("pos:\t0\nflags:\t02\n")).toBe(false);
		});

		function card(): GpuDevice {
			const dir = tmpdir();
			for (const name of ["renderD200", "nvidia7"])
				fs.writeFileSync(path.join(dir, name), "");
			return {
				...NVIDIA,
				renderNode: path.join(dir, "renderD200"),
				nvidiaNode: path.join(dir, "nvidia7"),
			};
		}

		it.each([
			["nvidiaNode", ":98765", true],
			["nvidiaNode", ":987650", false],
			// An open render node with no engine time is software rendering.
			["renderNode", ":98765", false],
		] as const)("a process holding %s on %s renders: %s", async (held, on, rendering) => {
			const gpu = card();
			const display = new l.GpuDisplay(gpu) as any;
			display._display = 98765;
			const child = await holding(gpu[held] as string, on);
			try {
				expect(display.usesGpu()).toBe(rendering);
			} finally {
				child.kill("SIGKILL");
			}
		});

		it("kill sweeps every process on the display", async () => {
			const gpu = card();
			const display = new l.GpuDisplay(gpu) as any;
			display._display = 98765;
			const child = await holding(gpu.renderNode, ":98765");
			const exited = new Promise((resolve) => child.once("exit", resolve));
			try {
				display.kill();
				expect(await exited).not.toBeUndefined();
			} finally {
				child.kill("SIGKILL");
			}
		});
	});
});
