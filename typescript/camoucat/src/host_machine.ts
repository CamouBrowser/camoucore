/**
 * This machine's class, as a Camoucat Pro lease sends it
 * (host.capability.host.machine). Twin of host_machine.py.
 *
 * A host profile's hardware half is the machine it runs on, so every lease says
 * which machine that is: its OS, CPU architecture, primary GPU, logical cores,
 * memory and the screen the browser presents. All of it is read from the OS
 * without starting a browser, and the slow reads (the GPU, macOS's display
 * list) once per process.
 */
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export interface MachineClass {
	os: "windows" | "macos" | "linux";
	arch: string;
	gpu: string;
	cores: number;
	memory_gb: number;
	screen: [number, number, number];
}

export const HOST_OS = (
	{ linux: "linux", darwin: "macos", win32: "windows" } as Record<
		string,
		MachineClass["os"]
	>
)[process.platform];

/** The machine class's `gpu` when no GPU draws the page. */
export const SOFTWARE = "software";

/** Firefox's headless widget reports this screen unless MOZ_HEADLESS_WIDTH/HEIGHT say otherwise. */
export const HEADLESS_SCREEN: [number, number] = [1366, 768];

/** Where lspci reads PCI names from. */
export const hostMachineDeps = {
	pciIds: [
		"/usr/share/hwdata/pci.ids",
		"/usr/share/misc/pci.ids",
		"/usr/share/pci.ids",
	],
	sysfs: "/sys/bus/pci/devices",
	run(command: string, args: string[]): string {
		return execFileSync(command, args, {
			encoding: "utf-8",
			stdio: ["ignore", "pipe", "ignore"],
			timeout: 5000,
		});
	},
};

// The display adapters Windows lists that draw nothing of their own.
const WINDOWS_STAND_INS = [
	"Microsoft Basic Display Adapter",
	"Microsoft Remote Display Adapter",
];
const WINDOWS_DISPLAY_CLASS =
	"HKLM\\SYSTEM\\CurrentControlSet\\Control\\Class\\{4d36e968-e325-11ce-bfc1-08002be10318}";

/**
 * The machine object of a mint: this machine, presenting `screen` ([width,
 * height, scale]) and drawing on the GPU at PCI address `gpu`, on none
 * (SOFTWARE), or on its primary one when the launch doesn't say.
 */
export function machineClass(
	screen: readonly number[],
	gpu: string | null = null,
): MachineClass | null {
	try {
		return {
			os: HOST_OS,
			arch: arch(),
			gpu: gpu === SOFTWARE ? SOFTWARE : gpuName(gpu),
			cores: Math.max(1, Math.min(1024, os.cpus().length || 1)),
			memory_gb: Math.max(
				1,
				Math.min(65536, Math.round(os.totalmem() / 2 ** 30)),
			),
			screen: checkedScreen(screen),
		};
	} catch {
		// The mint goes ahead without it: a host profile is then machine_unknown.
		return null;
	}
}

export function arch(machine: string = process.arch): string {
	const name = machine.toLowerCase();
	if (name === "arm64" || name === "aarch64") return "arm64";
	if (name === "x64" || name === "x86_64" || name === "amd64") return "x86_64";
	return name.slice(0, 32) || "unknown";
}

const gpuCache = new Map<string | null, string>();

/**
 * The model name of the GPU at PCI address `address` (Linux, where a launch
 * picks its card), or of the primary GPU, as the OS reports it; SOFTWARE on a
 * machine where the OS lists none.
 */
export function gpuName(address: string | null = null): string {
	let cached = gpuCache.get(address);
	if (cached === undefined) {
		let name: string | null;
		if (HOST_OS === "macos") name = macGpu(macDisplays());
		else if (HOST_OS === "windows") name = windowsGpu();
		else name = linuxGpu(hostMachineDeps.sysfs, address);
		cached = (name ?? "").trim().slice(0, 128) || SOFTWARE;
		gpuCache.set(address, cached);
	}
	return cached;
}

/** Forget what was read once per process (tests). */
export function forgetHostMachine(): void {
	gpuCache.clear();
	macCache = null;
}

// ── macOS ───────────────────────────────────────────────────────────────────

let macCache: any[] | null = null;

function macDisplays(): any[] {
	macCache ??=
		JSON.parse(
			hostMachineDeps.run("system_profiler", ["SPDisplaysDataType", "-json"]),
		).SPDisplaysDataType ?? [];
	return macCache as any[];
}

export function macGpu(adapters: any[]): string | null {
	for (const adapter of adapters) {
		const name = adapter.sppci_model ?? adapter._name;
		if (name) return String(name);
	}
	return null;
}

function pair(text: unknown): [number, number] | null {
	// "1728 x 1117 @ 120.00Hz", "3456 x 2234"
	const match = String(text ?? "").match(/^(\d+) x (\d+)/);
	return match ? [Number(match[1]), Number(match[2])] : null;
}

/** The main display in points, and its backing scale, from system_profiler's list. */
export function macMainDisplay(adapters: any[]): number[] | null {
	for (const adapter of adapters) {
		for (const display of adapter.spdisplays_ndrvs ?? []) {
			if (display.spdisplays_main !== "spdisplays_yes") continue;
			const points = pair(display._spdisplays_resolution);
			const pixels = pair(display._spdisplays_pixels) ?? points;
			if (points)
				return [
					points[0],
					points[1],
					pixels ? Math.round((pixels[0] / points[0]) * 100) / 100 : 1,
				];
		}
	}
	return null;
}

// ── Linux ───────────────────────────────────────────────────────────────────

function read(file: string): string {
	try {
		return fs.readFileSync(file, "utf-8").trim();
	} catch {
		return "";
	}
}

/** The GPU at `address`, else the boot GPU (the one the firmware drew with), else the first display controller. */
export function linuxGpu(
	root: string,
	address: string | null = null,
): string | null {
	let entries: string[];
	try {
		entries = fs.readdirSync(root);
	} catch {
		return null;
	}
	const devices = entries
		.filter((name) => read(path.join(root, name, "class")).startsWith("0x03"))
		.sort((a, b) => {
			const named = Number(b === address) - Number(a === address);
			const bootA = read(path.join(root, a, "boot_vga")) === "1" ? 0 : 1;
			const bootB = read(path.join(root, b, "boot_vga")) === "1" ? 0 : 1;
			return named || bootA - bootB || (a < b ? -1 : a > b ? 1 : 0);
		});
	if (!devices.length) return null;
	const device = devices[0];
	const vendor = read(path.join(root, device, "vendor")).slice(2);
	const product = read(path.join(root, device, "device")).slice(2);
	if (vendor === "10de") {
		const name = nvidiaName(device);
		if (name) return name;
	}
	return pciName(vendor, product) ?? `${vendor}:${product}`;
}

export function nvidiaName(address: string): string | null {
	let listing: string;
	try {
		listing = hostMachineDeps.run("nvidia-smi", [
			"--query-gpu=pci.bus_id,name",
			"--format=csv,noheader",
		]);
	} catch {
		return null;
	}
	for (const line of listing.split("\n")) {
		const comma = line.indexOf(",");
		if (comma < 0) continue;
		// nvidia-smi writes the domain with eight digits: 00000000:01:00.0
		const bus = line.slice(0, comma).trim().toLowerCase();
		if (bus.endsWith(address.toLowerCase()))
			return line.slice(comma + 1).trim();
	}
	return null;
}

/** The device's name in pci.ids, as lspci prints it. */
export function pciName(
	vendor: string,
	device: string,
	sources: readonly string[] = hostMachineDeps.pciIds,
): string | null {
	for (const source of sources) {
		let lines: string[];
		try {
			lines = fs.readFileSync(source, "utf-8").split("\n");
		} catch {
			continue;
		}
		let inVendor = false;
		for (const line of lines) {
			if (!line || line.startsWith("#")) continue;
			if (!line.startsWith("\t"))
				inVendor = line.slice(0, 4).toLowerCase() === vendor.toLowerCase();
			else if (
				inVendor &&
				!line.startsWith("\t\t") &&
				line.slice(1, 5).toLowerCase() === device.toLowerCase()
			)
				return line.slice(5).trim();
		}
	}
	return null;
}

// ── Windows ─────────────────────────────────────────────────────────────────

function windowsGpu(): string | null {
	const out = hostMachineDeps.run("reg", [
		"query",
		WINDOWS_DISPLAY_CLASS,
		"/s",
		"/v",
		"DriverDesc",
	]);
	const names: string[] = [];
	let adapter = false;
	for (const line of out.split(/\r?\n/)) {
		if (line.startsWith("HKEY_")) {
			// Only the numbered adapter keys (…\0000), as the Python twin reads them.
			adapter = /\\\d+$/.test(line.trim());
			continue;
		}
		const match = line.match(/^\s+DriverDesc\s+REG_SZ\s+(.*)$/);
		if (adapter && match) names.push(match[1].trim());
	}
	const real = names.filter((name) => !WINDOWS_STAND_INS.includes(name));
	return real[0] ?? names[0] ?? null;
}

// ── the screen ──────────────────────────────────────────────────────────────

/** This machine's primary display in CSS pixels, and its scale; null when it has none. */
export function primaryDisplay(): number[] | null {
	try {
		if (HOST_OS === "macos") return macMainDisplay(macDisplays());
		if (HOST_OS === "windows") {
			// DPI-unaware bounds are CSS pixels; the video controller's mode is physical.
			const script =
				"Add-Type -AssemblyName System.Windows.Forms; " +
				"$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; " +
				"$v = Get-CimInstance Win32_VideoController | Where-Object CurrentHorizontalResolution | Select-Object -First 1; " +
				'"$($b.Width) $($b.Height) $($v.CurrentHorizontalResolution)"';
			const [width, height, physical] = hostMachineDeps
				.run("powershell", ["-NoProfile", "-Command", script])
				.trim()
				.split(/\s+/)
				.map(Number);
			if (!(width > 0 && height > 0)) return null;
			const scale =
				physical > 0 ? Math.round((physical / width) * 100) / 100 : 1;
			return [width, height, scale];
		}
		const out = hostMachineDeps.run("xrandr", ["--current"]);
		let first: number[] | null = null;
		for (const line of out.split("\n")) {
			if (!/\bconnected\b/.test(line)) continue;
			const match = line.match(/\b(\d+)x(\d+)\+\d+\+\d+/);
			if (!match) continue;
			const screen = [Number(match[1]), Number(match[2]), 1];
			if (/\bprimary\b/.test(line)) return screen;
			first ??= screen;
		}
		return first;
	} catch {
		return null;
	}
}

function checkedScreen(screen: readonly number[]): [number, number, number] {
	const [width, height, scale] = [
		Math.trunc(Number(screen[0])),
		Math.trunc(Number(screen[1])),
		Number(screen[2]),
	];
	if (!(width >= 1 && height >= 1 && scale > 0 && scale <= 8))
		throw new Error(`not a screen: ${JSON.stringify(screen)}`);
	return [width, height, scale];
}
