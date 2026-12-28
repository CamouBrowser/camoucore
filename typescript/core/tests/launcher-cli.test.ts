/**
 * core/src/launcher/cli.ts, a launcher's command line, for a Firefox and a
 * Chromium launcher (launchers.ts). Twin of python/core/tests/test_cli.py.
 *
 * `fetch` installs a named build with one GitHub API call, and fails loudly.
 * A fetch that names its build, explicitly or through the release's browser
 * pin, reads that build's release by tag instead of syncing every repository
 * first. The sync spent a request per source on every fetch, which exhausted
 * the unauthenticated API quota on shared CI runners, and it reads only the
 * newest page of releases, so an older build could not be found at all
 * (camoucat#919). Every fetch that installs nothing exits non-zero, so CI
 * stops at the step that failed.
 */
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import {
	afterAll,
	afterEach,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";
import { ValueError } from "../src/exceptions.js";
import { Cli } from "../src/launcher/cli.js";
import type { GpuDevice } from "../src/launcher/gpudisplay.js";
import { InstalledVersion } from "../src/launcher/multiversion.js";
import { API, bind, ENGINES, type TestLauncher } from "./launchers.js";

/** What the mocked modules read: set by a test, reset before each. */
const state = vi.hoisted(() => ({
	allowGeoip: false,
	geoipDir: "",
	geoipGone: false,
	modelFetched: false,
	/** stdin's lines, then EOF. */
	answers: [] as string[],
	/** The installed wrapper's version (wrapperVersion). */
	wrapper: null as string | null,
}));

vi.mock("../src/launcher/pkgman.js", async (load) => ({
	...(await load<typeof import("../src/launcher/pkgman.js")>()),
	wrapperVersion: () => state.wrapper,
}));

vi.mock("../src/geolocation.js", async (load) => {
	const actual = await load<typeof import("../src/geolocation.js")>();
	const fsm = await import("node:fs");
	const osm = await import("node:os");
	const pathm = await import("node:path");
	state.geoipDir = fsm.mkdtempSync(
		pathm.join(osm.tmpdir(), "camoucore-cli-geoip-"),
	);
	return {
		...actual,
		GEOIP_DIR: state.geoipDir,
		allowGeoip: () => state.allowGeoip,
		downloadMmdb: async () => undefined,
		loadGeoipConfig: (...args: Parameters<typeof actual.loadGeoipConfig>) => {
			if (state.geoipGone) {
				throw new ValueError("GeoIP database 'Gone' not found. Available: []");
			}
			return actual.loadGeoipConfig(...args);
		},
	};
});

vi.mock("../src/browserforge-model.js", async (load) => ({
	...(await load<typeof import("../src/browserforge-model.js")>()),
	ensureModel: () => {
		state.modelFetched = true;
	},
}));

vi.mock("node:readline", async (load) => ({
	...(await load<typeof import("node:readline")>()),
	createInterface: () => {
		const rl = Object.assign(new EventEmitter(), { close() {} });
		queueMicrotask(() => {
			for (const line of state.answers) rl.emit("line", line);
			rl.emit("close");
		});
		return rl;
	},
}));

const NVIDIA: GpuDevice = {
	pciAddress: "0000:01:00.0",
	renderNode: "/dev/dri/renderD129",
	cardNode: "/dev/dri/card1",
	vendorId: "0x10de",
	deviceId: "0x2c02",
	kernelDriver: "nvidia",
	nvidiaNode: "/dev/nvidia0",
};
const AMD: GpuDevice = {
	pciAddress: "0000:6f:00.0",
	renderNode: "/dev/dri/renderD128",
	cardNode: "/dev/dri/card0",
	vendorId: "0x1002",
	deviceId: "0x744c",
	kernelDriver: "amdgpu",
	nvidiaNode: null,
};

afterAll(() => {
	fs.rmSync(state.geoipDir, { recursive: true, force: true });
});

describe.each(ENGINES)("%s", (name, engine) => {
	let tmp: string;
	let l: TestLauncher;
	let output: string;
	let served: Map<string, unknown>;
	let requested: string[];
	let installs: Array<[string, boolean]>;

	beforeEach(() => {
		tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-cli-"));
		l = bind(tmp, name, engine);
		fs.mkdirSync(l.home);
		vi.stubEnv("HOME", l.home);
		Object.assign(state, {
			allowGeoip: false,
			geoipGone: false,
			modelFetched: false,
			answers: [],
			wrapper: null,
		});
		process.exitCode = undefined;
		output = "";
		served = new Map();
		requested = [];
		installs = [];
		vi.spyOn(process.stdout, "write").mockImplementation((chunk) => {
			output += String(chunk);
			return true;
		});
		vi.stubGlobal("fetch", async (url: string) => {
			requested.push(url);
			return served.has(url)
				? new Response(JSON.stringify(served.get(url)))
				: new Response("", { status: 404, statusText: "Not Found" });
		});
		vi.spyOn(l.Fetcher.prototype, "install").mockImplementation(async function (
			this: InstanceType<typeof l.Fetcher>,
		) {
			installs.push([this.verstr, this.isPrerelease]);
			return true;
		});
	});

	afterEach(() => {
		process.exitCode = undefined;
		vi.unstubAllEnvs();
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
		fs.rmSync(tmp, { recursive: true, force: true });
	});

	const run = (...args: string[]) => l.cli.run(["node", name, ...args]);

	function release(
		tag: string,
		build: string,
		{ version = "156.0.1", prerelease = false, iface = 0 } = {},
	) {
		const official = l.RepoConfig.getDefault();
		const manifest = `https://example.invalid/${tag}/manifest.json`;
		served.set(manifest, { interface: iface || l.constraints.INTERFACE });
		return {
			tag_name: tag,
			prerelease,
			assets: [
				{
					name: `${name}-${version}-${build}-${official.getOsName()}.${official.getArch()}.zip`,
					browser_download_url: `https://example.invalid/${tag}/browser.zip`,
					digest: `sha256:${"ab".repeat(32)}`,
					created_at: "2026-10-01T00:00:00Z",
				},
				{ name: "manifest.json", id: tag, browser_download_url: manifest },
			],
		};
	}

	const apiRequests = () =>
		requested.filter((url) => url.startsWith("https://api.github.com/"));

	// ----------------------------------------------------------------------
	// list
	// ----------------------------------------------------------------------

	it("list all --path shows the path of an installed build", async () => {
		const install = "/cache/browsers/official/152.0.4-beta.30";
		fs.mkdirSync(path.dirname(l.multiversion.repoCacheFile), {
			recursive: true,
		});
		fs.writeFileSync(
			l.multiversion.repoCacheFile,
			JSON.stringify({
				repos: [
					{
						name: "official",
						versions: [{ version: "152.0.4", build: "beta.30" }],
					},
				],
			}),
		);
		const installed = new InstalledVersion({
			repoName: "official",
			version: new l.Version("beta.30", "152.0.4"),
			path: install,
		});
		vi.spyOn(l.multiversion, "listInstalled").mockReturnValue([installed]);

		await run("list", "all", "--path");

		expect(process.exitCode ?? 0).toBe(0);
		expect(output).toContain(install);
	});

	it("messages name the launcher", async () => {
		await run("list", "all");
		expect(output).toContain(`No repo cache found. Run '${name} sync' first.`);
	});

	// The launcher's version is the package the user installed, the browser
	// repository's wrapper, and camoucore has its own row (#63).
	it("version shows the installed package and camoucore apart", async () => {
		state.wrapper = "0.5.11";
		await run("version");
		const rows = output.split("\n").map((line) => line.trim().split(/\s+/));
		expect(rows).toContainEqual([l.product.title, "v0.5.11"]);
		expect(rows).toContainEqual(["camoucore", "v0.5.0"]);
		expect(l.cli.program().version()).toBe("0.5.11");
	});

	it("version without a wrapper shows camoucore alone", async () => {
		await run("version");
		const rows = output.split("\n").map((line) => line.trim().split(/\s+/));
		expect(rows).toContainEqual([l.product.title, "?"]);
		expect(rows).toContainEqual(["camoucore", "v0.5.0"]);
		expect(l.cli.program().version()).toBe("0.5.0");
	});

	// ----------------------------------------------------------------------
	// GeoIP: an explicit source that is gone from the list
	// ----------------------------------------------------------------------

	it("reports an explicit source missing from the list", async () => {
		state.allowGeoip = true;
		state.geoipGone = true;
		for (const command of ["version", "list"]) await run(command);
		expect(process.exitCode ?? 0).toBe(0);
		expect(output.match(/'Gone' not found/g)).toHaveLength(2);
	});

	// ----------------------------------------------------------------------
	// sync
	// ----------------------------------------------------------------------

	it("sync keeps builds needing an upgrade out of the installable list", async () => {
		const newer = l.constraints.INTERFACE + 1;
		served.set(API, [
			release("v156.0.1-beta.40", "beta.40", { iface: newer }),
			release("v156.0.1-beta.39", "beta.39"),
		]);

		await run("sync");

		const cache = JSON.parse(
			fs.readFileSync(l.multiversion.repoCacheFile, "utf8"),
		);
		expect(cache.repos[0].versions.map((v: any) => v.build)).toEqual([
			"beta.39",
		]);
		expect(cache.incompatible).toEqual([
			{
				repo: "Official",
				version: "156.0.1",
				build: "beta.40",
				interface: newer,
			},
		]);
		expect(output).toContain(`v156.0.1-beta.40 needs a newer ${name} package`);
	});

	// ----------------------------------------------------------------------
	// fetch
	// ----------------------------------------------------------------------

	it("fetches a named build with one API call", async () => {
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33"),
		);

		await run("fetch", "official/156.0.1-beta.33");

		expect(process.exitCode ?? 0).toBe(0);
		expect(apiRequests()).toEqual([`${API}/tags/v156.0.1-beta.33`]);
		expect(installs).toEqual([["156.0.1-beta.33", false]]);
		expect(state.modelFetched).toBe(true);
	});

	it("a fetch keeps what else the cache folder holds", async () => {
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33"),
		);
		const profile = path.join(l.root, "pro/profiles/mine/cookies.sqlite");
		fs.mkdirSync(path.dirname(profile), { recursive: true });
		fs.writeFileSync(profile, "mine");

		await run("fetch", "official/156.0.1-beta.33");

		expect(installs).toEqual([["156.0.1-beta.33", false]]);
		expect(fs.readFileSync(profile, "utf-8")).toBe("mine");
	});

	it("fetches the paired build with one API call", async () => {
		vi.spyOn(l.pins, "effectivePin").mockReturnValue({
			tag: "v156.0.1-beta.33",
			repo: "owner/browser",
			repoName: "official",
			version: "156.0.1",
			build: "beta.33",
		});
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33", { prerelease: true }),
		);

		await run("fetch");

		expect(process.exitCode ?? 0).toBe(0);
		expect(apiRequests()).toEqual([`${API}/tags/v156.0.1-beta.33`]);
		expect(installs).toEqual([["156.0.1-beta.33", true]]);
	});

	it("finds a build without its own tag by syncing", async () => {
		// Early alphas were published under other tags (v146-hardware holds 146.0.1-alpha.25).
		served.set(API, [
			release("v146-hardware", "alpha.25", { version: "146.0.1" }),
		]);
		state.answers = ["y"];

		await run("fetch", "official/146.0.1-alpha.25");

		expect(process.exitCode ?? 0).toBe(0);
		expect(installs).toEqual([["146.0.1-alpha.25", true]]);
	});

	it("fails the fetch for a build that does not exist", async () => {
		served.set(API, []);

		await run("fetch", "official/156.0.1-beta.99");

		expect(process.exitCode).toBe(1);
		expect(output).toContain("not found");
		expect(installs).toEqual([]);
	});

	it("fails the fetch when the install fails", async () => {
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33"),
		);
		vi.mocked(l.Fetcher.prototype.install).mockRejectedValue(
			new Error(
				"404 Client Error: Not Found for url: https://example.invalid/browser.zip",
			),
		);

		await run("fetch", "official/156.0.1-beta.33");

		expect(process.exitCode).toBe(1);
		expect(output).toContain("Release not found (404)");
		expect(output).toContain(
			`Run '${name} sync' to refresh available versions.`,
		);
	});

	it("fails the fetch when the lookup is rate limited", async () => {
		vi.stubGlobal("fetch", async (url: string) => {
			requested.push(url);
			return new Response("", {
				status: 403,
				statusText: "rate limit exceeded",
			});
		});

		await run("fetch", "official/156.0.1-beta.33");

		expect(process.exitCode).toBe(1);
		expect(output).toContain("403");
		expect(installs).toEqual([]);
	});

	it("fails the fetch when nobody confirms a prerelease", async () => {
		// CI has no terminal to answer the prerelease prompt; the fetch must not pass.
		served.set(
			`${API}/tags/v158.0-beta.40`,
			release("v158.0-beta.40", "beta.40", {
				version: "158.0",
				prerelease: true,
			}),
		);

		await run("fetch", "official/158.0-beta.40");

		expect(process.exitCode).toBe(1);
		expect(output).toContain("Installation cancelled.");
		expect(installs).toEqual([]);
	});

	it("fetch installs the default addons of a launcher that has them", async () => {
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33"),
		);
		let fetched = 0;
		l.cli.hooks.fetchDefaultAddons = async () => {
			fetched += 1;
		};

		await run("fetch", "official/156.0.1-beta.33");

		expect(process.exitCode ?? 0).toBe(0);
		expect(fetched).toBe(1);
	});

	it("a failed addon install fails the fetch", async () => {
		served.set(
			`${API}/tags/v156.0.1-beta.33`,
			release("v156.0.1-beta.33", "beta.33"),
		);
		l.cli.hooks.fetchDefaultAddons = async () => {
			throw new Error("sha256 mismatch");
		};

		await run("fetch", "official/156.0.1-beta.33");

		expect(process.exitCode).toBe(1);
		expect(output).toContain(
			"Error installing the default addons: sha256 mismatch",
		);
	});

	// ----------------------------------------------------------------------
	// virtual-gpu
	// ----------------------------------------------------------------------

	it("gpu-xorg-config and gpu-setup print the config and the script", async () => {
		const select = l.virtualGpu.selectGpu;
		vi.spyOn(l.virtualGpu, "selectGpu").mockImplementation((selector) =>
			select(selector, [NVIDIA, AMD]),
		);

		await run("gpu-xorg-config", "01:00.0");
		expect(output).toBe(l.virtualGpu.xorgConfig(NVIDIA));

		output = "";
		await run("gpu-setup", "6f:00.0");
		expect(output).toBe(l.virtualGpu.setupScript(AMD));
		expect(process.exitCode ?? 0).toBe(0);
	});

	// ----------------------------------------------------------------------
	// defaults
	// ----------------------------------------------------------------------

	it("defaults writes the user's copy once and prints its path", async () => {
		const mine = path.join(tmp, "config", "defaults.json");
		vi.stubEnv(l.product.envVar("DEFAULTS"), mine);

		await run("defaults");

		expect(process.exitCode ?? 0).toBe(0);
		expect(output.trim()).toBe(mine);
		expect(fs.readFileSync(mine, "utf8")).toBe(
			fs.readFileSync(l.defaultsFile, "utf8"),
		);

		fs.writeFileSync(mine, '{"telemetry": false}');
		await run("defaults");
		expect(fs.readFileSync(mine, "utf8")).toBe('{"telemetry": false}');
	});

	it("a launcher without launch defaults has no defaults command", () => {
		const names = (cli: Cli) => cli.program().commands.map((c) => c.name());
		const cli = new Cli(l.pkgman, { ...l.cli.hooks, defaultsFile: undefined });
		expect(names(cli)).not.toContain("defaults");
		expect(names(l.cli)).toContain("defaults");
	});
});
