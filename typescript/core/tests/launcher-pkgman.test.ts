/**
 * core/src/launcher/pkgman.ts for a Firefox and a Chromium launcher
 * (launchers.ts). Twin of python/core/tests/test_version_floor_upgrade.py,
 * test_browser_interface.py, test_profile_directory.py and test_pkgman_pin.py.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
	FileNotFoundError,
	ProfileDirectoryError,
	UnsupportedVersion,
} from "../src/exceptions.js";
import {
	AvailableVersion,
	formatAssetDate,
	installedPackageVersion,
	parseSemver,
	resolvedPlaywrightVersion,
	resolvedPlaywrightVersionStr,
	Version,
	wrapperVersion,
} from "../src/launcher/pkgman.js";
import { FIREFOX, Product } from "../src/product.js";
import {
	API,
	bind,
	ENGINES,
	NotInstalled,
	type TestLauncher,
} from "./launchers.js";

describe("Version", () => {
	it("orders alpha < beta < numeric builds, numerically within a channel", () => {
		expect(new Version("alpha.5").lessThan(new Version("beta.5"))).toBe(true);
		expect(new Version("beta.5").lessThan(new Version("alpha.5"))).toBe(false);
		expect(new Version("beta.9").lessThan(new Version("beta.20"))).toBe(true);
		expect(new Version("beta.20").equals(new Version("beta.20"))).toBe(true);
	});

	it("reports the full version string and the alpha channel", () => {
		expect(new Version("beta.28", "152.0.4").fullString).toBe(
			"152.0.4-beta.28",
		);
		expect(new Version("alpha.26").isAlpha).toBe(true);
		expect(new Version("beta.26").isAlpha).toBe(false);
	});

	it.each([
		["0.5.8", [0, 5, 8]],
		["0.5.8b1", [0, 5, 8]],
		["0.5.8rc2", [0, 5, 8]],
		["0.5.8.dev3", [0, 5, 8]],
		["0.5.8-beta.1", [0, 5, 8]],
		["^0.5.0", [0, 5, 0]],
		["1", [1, 0, 0]],
	])("a library version %s parses as its release", (raw, expected) => {
		expect(parseSemver(raw)).toEqual(expected);
	});

	it("reads the resolved playwright-core", () => {
		const version = resolvedPlaywrightVersion();
		expect(version).not.toBeNull();
		expect(resolvedPlaywrightVersionStr()).toBe(version?.join("."));
	});
});

describe("wrapperVersion", () => {
	// Any installed package stands in for the browser repository's wrapper.
	it("is the first of the launcher's names installed as a package", () => {
		const installed = installedPackageVersion("playwright-core");
		expect(installed).not.toBeNull();
		const alias = new Product("camoutestfox", "Camoutestfox", FIREFOX, [
			"playwright-core",
		]);
		expect(wrapperVersion(alias)).toBe(installed);
		const none = new Product("camoutestfox", "Camoutestfox", FIREFOX);
		expect(wrapperVersion(none)).toBeNull();
	});
});

describe("formatAssetDate", () => {
	const now = new Date("2026-08-02T00:00:00Z");
	it("omits the year for the current year, and includes another", () => {
		expect(formatAssetDate("2026-03-14T10:00:00Z", now)).toMatch(/^Mar 1[34]$/);
		expect(formatAssetDate("2024-03-14T10:00:00Z", now)).toMatch(
			/^Mar 1[34], 2024$/,
		);
	});

	it("returns empty for missing or unparseable input", () => {
		expect(formatAssetDate(undefined)).toBe("");
		expect(formatAssetDate("not-a-date")).toBe("");
	});
});

it("AvailableVersion.toMetadata writes unknown fields as null, as orjson does for None", () => {
	const v = new AvailableVersion({
		version: new Version("beta.30", "152.0.4"),
		url: "u",
		isPrerelease: false,
	});
	expect(JSON.stringify(v.toMetadata())).toBe(
		'{"version":"152.0.4","build":"beta.30","prerelease":false,"asset_id":null,"asset_size":null,"asset_updated_at":null,"sha256":null,"created_at":null,"interface":1}',
	);
});

const PIN = {
	tag: "v156.0.1-beta.33",
	repo: "owner/browser",
	repo_name: "Official",
	version: "156.0.1",
	build: "beta.33",
};

describe.each(ENGINES)("%s", (name, engine) => {
	let tmp: string;
	let l: TestLauncher;
	let served: Map<string, unknown>;
	let fetched: string[];
	let warned: string[];

	beforeEach(() => {
		tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-pkgman-"));
		l = bind(tmp, name, engine);
		fs.mkdirSync(l.home);
		vi.stubEnv("HOME", l.home);
		served = new Map();
		fetched = [];
		vi.stubGlobal("fetch", async (url: string) => {
			fetched.push(url);
			return new Response(JSON.stringify(served.get(url)));
		});
		warned = [];
		vi.spyOn(process, "emitWarning").mockImplementation(((msg: unknown) => {
			warned.push(String(msg));
		}) as typeof process.emitWarning);
	});

	afterEach(() => {
		vi.unstubAllEnvs();
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
		for (const p of [l.home, path.join(tmp, "user")]) {
			try {
				fs.chmodSync(p, 0o700);
			} catch {}
		}
		fs.rmSync(tmp, { recursive: true, force: true });
	});

	/** Installs in the given layout under the launcher's cache. */
	function install(
		layout: "versioned" | "legacy",
		build: string,
		floor: string,
	) {
		const root = l.root;
		fs.mkdirSync(root, { recursive: true });
		fs.writeFileSync(path.join(root, ".0.5_FLAG"), "");
		fs.writeFileSync(path.join(root, "repo_cache.json"), "{}");
		let versionDir: string;
		if (layout === "versioned") {
			const relative = `browsers/official/152.0.4-${build}`;
			fs.writeFileSync(
				path.join(root, "config.json"),
				JSON.stringify({ active_version: relative }),
			);
			versionDir = path.join(root, relative);
			fs.mkdirSync(versionDir, { recursive: true });
		} else {
			fs.writeFileSync(path.join(root, "config.json"), "{}");
			versionDir = root;
		}
		fs.writeFileSync(
			path.join(versionDir, "version.json"),
			JSON.stringify({ version: "152.0.4", build }),
		);
		l.pkgman.deps.versionMin = () => new l.Version(floor);
		// The floor under test is the minimum alone unless a test says otherwise.
		l.pkgman.deps.resolvedPlaywrightVersion = () => null;
		return root;
	}

	describe("RepoConfig", () => {
		it("reads the launcher's repos.yml, fallback repos and all", () => {
			const official = l.RepoConfig.getDefault();
			expect(official).toBeInstanceOf(l.RepoConfig);
			expect(official.repos).toEqual(["owner/browser", "mirror/browser"]);
			expect(official.repo).toBe("owner/browser");
			expect(l.RepoConfig.getDefaultName()).toBe("Official");
		});

		it("builds an asset regex for this platform only", () => {
			const pattern = l.RepoConfig.getDefault().buildPattern("lin", "x86_64");
			const match = pattern.exec(`${name}-152.0.4-beta.28-lin.x86_64.zip`);
			expect(match?.groups?.version).toBe("152.0.4");
			expect(match?.groups?.build).toBe("beta.28");
			expect(pattern.exec(`${name}-152.0.4-beta.28-win.x86_64.zip`)).toBeNull();
			// A release's checksum beside each package is not a package.
			expect(
				pattern.exec(`${name}-152.0.4-beta.28-lin.x86_64.zip.sha256`),
			).toBeNull();
		});

		it("applies the stable channel's build floor", () => {
			const official = l.RepoConfig.getDefault();
			expect(official.isVersionSupported(new Version("beta.28"), false)).toBe(
				true,
			);
			expect(official.isVersionSupported(new Version("beta.10"), false)).toBe(
				false,
			);
			expect(official.isVersionSupported(new Version("alpha.1"), true)).toBe(
				true,
			);
		});
	});

	it("reads version.json like the Python twin (release/tag win over build)", () => {
		const dir = path.join(tmp, "vj");
		fs.mkdirSync(dir);
		const write = (data: object) =>
			fs.writeFileSync(path.join(dir, "version.json"), JSON.stringify(data));
		write({ version: "1.0", build: "beta.1" });
		expect(l.pkgman.versionFromPath(dir)).toBeInstanceOf(l.Version);
		expect(l.pkgman.versionFromPath(dir).fullString).toBe("1.0-beta.1");
		write({ version: "1.0", build: "beta.1", release: "beta.2" });
		expect(l.pkgman.versionFromPath(dir).build).toBe("beta.2");
		write({ version: "1.0", tag: "beta.3" });
		expect(l.pkgman.versionFromPath(dir).build).toBe("beta.3");
		fs.rmSync(path.join(dir, "version.json"));
		expect(() => l.pkgman.versionFromPath(dir)).toThrow(FileNotFoundError);
		expect(() => l.pkgman.versionFromPath(dir)).toThrow(
			`Please run \`${name} fetch\` to install.`,
		);
	});

	describe("the browser floor", () => {
		for (const layout of ["versioned", "legacy"] as const) {
			it(`reports a below-floor ${layout} install as outdated, never as missing`, () => {
				install(layout, "beta.29", "beta.30");
				expect(() => l.pkgman.browserPath()).toThrow(UnsupportedVersion);
			});
		}

		it("keeps an at-floor install", () => {
			const root = install("versioned", "beta.30", "beta.30");
			expect(l.pkgman.browserPath()).toBe(
				path.join(root, "browsers/official/152.0.4-beta.30"),
			);
		});

		/** Have a download install beta.30, and record that it did. */
		function stubFetch() {
			const installed: boolean[] = [];
			l.pkgman.deps.newFetcher = async () => ({
				async install() {
					installed.push(true);
					const relative = "browsers/official/152.0.4-beta.30";
					fs.mkdirSync(path.join(l.root, relative), { recursive: true });
					fs.writeFileSync(
						path.join(l.root, relative, "version.json"),
						JSON.stringify({ version: "152.0.4", build: "beta.30" }),
					);
					fs.writeFileSync(
						path.join(l.root, "config.json"),
						JSON.stringify({ active_version: relative }),
					);
				},
			});
			return installed;
		}

		it("upgrades a below-floor install instead of raising", async () => {
			const root = install("versioned", "beta.29", "beta.30");
			const installed = stubFetch();
			expect(await l.pkgman.ensureInstalled()).toBe(
				path.join(root, "browsers/official/152.0.4-beta.30"),
			);
			expect(installed).toEqual([true]);
		});

		it("a folder without a browser is not installed, and a launch keeps its files", async () => {
			// Launches by an explicit executable path leave files here, and no
			// install flag.
			const profile = path.join(l.root, "pro/profiles/mine/cookies.sqlite");
			fs.mkdirSync(path.dirname(profile), { recursive: true });
			fs.writeFileSync(profile, "mine");

			expect(() => l.pkgman.browserPath()).toThrow(NotInstalled);
			expect(fs.readFileSync(profile, "utf-8")).toBe("mine");

			const installed = stubFetch();
			await l.pkgman.ensureInstalled();
			expect(installed).toEqual([true]);
			expect(fs.readFileSync(profile, "utf-8")).toBe("mine");
		});

		it.each([
			"build",
			"release",
			"tag",
		])("a flat install is outdated whatever its %s, and a launch keeps it", async (key) => {
			// The layout from before builds were installed side by side. Its
			// version is not read by installedVerStr(), so launching it would
			// only fail later.
			fs.mkdirSync(l.root);
			const old = path.join(l.root, "version.json");
			fs.writeFileSync(
				old,
				JSON.stringify({ version: "152.0.4", [key]: "beta.30" }),
			);

			expect(() => l.pkgman.browserPath()).toThrow(
				`${l.product.title} executable is outdated.`,
			);

			const installed = stubFetch();
			expect(await l.pkgman.ensureInstalled()).toBe(
				path.join(l.root, "browsers/official/152.0.4-beta.30"),
			);
			expect(installed).toEqual([true]);
			expect(fs.existsSync(old)).toBe(true);
		});

		it("an unsatisfiable floor reports instead of recursing", async () => {
			install("versioned", "beta.29", "beta.30");
			const attempts: boolean[] = [];
			l.pkgman.deps.newFetcher = async () => ({
				async install() {
					attempts.push(true); // newest published build is still below the floor
				},
			});
			await expect(l.pkgman.ensureInstalled()).rejects.toThrow(
				`No available ${l.product.title} build`,
			);
			expect(attempts).toEqual([true]);
		});

		const playwright = (version: number[] | null) => {
			l.pkgman.deps.resolvedPlaywrightVersion = () => version;
		};

		it.each([
			[[1, 53, 0], "alpha.1"],
			[[1, 60, 0], "alpha.1"],
			[[1, 61, 0], "beta.30"],
			[[1, 62, 0], "beta.30"],
			[null, "alpha.1"],
		])("on Playwright %j is %s", (version, floor) => {
			playwright(version);
			expect(l.pkgman.effectiveVersionMin().build).toBe(floor);
		});

		it("keeps a below-floor install on old Playwright, and moves it on new", () => {
			install("versioned", "beta.29", "alpha.1");
			playwright([1, 60, 0]);
			expect(path.basename(l.pkgman.browserPath())).toBe("152.0.4-beta.29");
			playwright([1, 62, 0]);
			expect(() => l.pkgman.browserPath()).toThrow(UnsupportedVersion);
		});

		it("is what the launcher's Version.isSupported() reads", () => {
			playwright([1, 62, 0]);
			expect(new l.Version("beta.28").isSupported()).toBe(false);
			expect(new l.Version("beta.30").isSupported()).toBe(true);
			expect(new l.Version("1").isSupported()).toBe(false);
		});
	});

	describe("the browser interface", () => {
		const iface = () => l.constraints.INTERFACE;

		function release(tag: string, build: string, manifest?: object) {
			const assets: Array<Record<string, unknown>> = [
				{
					name: `${name}-156.0.1-${build}-lin.x86_64.zip`,
					browser_download_url: `https://example.invalid/${tag}/browser.zip`,
				},
			];
			if (manifest) {
				const url = `https://example.invalid/${tag}/manifest.json`;
				served.set(url, manifest);
				assets.push({
					name: "manifest.json",
					id: tag,
					browser_download_url: url,
				});
			}
			return { tag_name: tag, prerelease: false, assets } as any;
		}

		it("is 1 without a manifest, and nothing is fetched", async () => {
			expect(
				await l.pkgman.releaseInterface(release("v156.0.1-beta.31", "beta.31")),
			).toBe(1);
			expect(fetched).toEqual([]);
		});

		it("is 1 when the manifest predates the field, and is read once", async () => {
			const r = release("v156.0.1-beta.33", "beta.33", { schema: 1 });
			expect(await l.pkgman.releaseInterface(r)).toBe(1);
			await l.pkgman.releaseInterface(r);
			expect(fetched).toHaveLength(1);
		});

		it("the fetcher skips a browser this library cannot drive", async () => {
			const fetcher = Object.create(l.Fetcher.prototype);
			fetcher.repoConfig = l.RepoConfig.getDefault();
			fetcher.pattern = fetcher.repoConfig.buildPattern("lin", "x86_64");
			fetcher.githubRepos = ["owner/browser"];
			fetcher.getReleases = async () => [
				release("v156.0.1-beta.40", "beta.40", { interface: iface() + 1 }),
				release("v156.0.1-beta.39", "beta.39", { interface: iface() }),
			];
			vi.spyOn(process.stdout, "write").mockImplementation(() => true);
			const [version] = await fetcher.getAsset();
			expect(version.build).toBe("beta.39");
			expect(fetcher.installedInterface).toBe(iface());
		});

		it("sync lists only browsers this library can drive", async () => {
			served.set(API, [
				release("v156.0.1-beta.40", "beta.40", { interface: iface() + 1 }),
				release("v156.0.1-beta.39", "beta.39", { interface: iface() }),
				release("v156.0.1-beta.31", "beta.31"),
			]);
			const out: string[] = [];
			vi.spyOn(process.stdout, "write").mockImplementation((chunk) => {
				out.push(String(chunk));
				return true;
			});
			const versions = await l.pkgman.listAvailableVersions(
				undefined,
				true,
				"lin",
				"x86_64",
			);
			expect(versions.map((v) => v.version.build)).toEqual([
				"beta.39",
				"beta.31",
			]);
			expect(versions.map((v) => v.interface)).toEqual([iface(), 1]);
			expect(out.join("")).toContain(`needs a newer ${name} package`);
		});

		function activeInstall(version?: number) {
			const relative = "browsers/official/156.0.1-beta.40";
			const dir = path.join(l.root, relative);
			fs.mkdirSync(dir, { recursive: true });
			fs.writeFileSync(path.join(l.root, ".0.5_FLAG"), "");
			fs.writeFileSync(
				path.join(l.root, "config.json"),
				JSON.stringify({ active_version: relative }),
			);
			const metadata: Record<string, unknown> = {
				version: "156.0.1",
				build: "beta.40",
			};
			if (version !== undefined) metadata.interface = version;
			fs.writeFileSync(
				path.join(dir, "version.json"),
				JSON.stringify(metadata),
			);
			return dir;
		}

		it("a launch refuses an installed browser this library cannot drive", () => {
			activeInstall(iface() + 1);
			expect(() => l.pkgman.browserPath()).toThrow(
				`npm install ${name}@latest`,
			);
		});

		it.each([
			[false],
			[true],
		])("a launch keeps a browser it can drive (interface recorded: %s)", (recorded) => {
			const dir = activeInstall(recorded ? iface() : undefined);
			expect(l.pkgman.browserPath()).toBe(dir);
		});

		function synced(incompatible: object[]) {
			fs.mkdirSync(l.root, { recursive: true });
			fs.writeFileSync(
				path.join(l.root, "repo_cache.json"),
				JSON.stringify({ repos: [], incompatible }),
			);
		}

		it("a launch warns once when sync found a browser that needs an upgrade", () => {
			synced([
				{
					repo: "Official",
					version: "156.0.1",
					build: "beta.40",
					interface: 9,
				},
				{
					repo: "Official",
					version: "156.0.1",
					build: "beta.41",
					interface: 9,
				},
			]);
			l.pkgman.warnIfPackageOutdated();
			l.pkgman.warnIfPackageOutdated();
			expect(warned).toHaveLength(1);
			expect(warned[0]).toMatch(
				new RegExp(
					`v156\\.0\\.1-beta\\.41 needs a newer ${name} package.*npm install ${name}@latest`,
				),
			);
		});

		it("is silent when every synced browser is drivable", () => {
			synced([]);
			l.pkgman.warnIfPackageOutdated();
			expect(warned).toEqual([]);
		});
	});

	describe("the Linux profile directory", () => {
		const profileDir = (home: string) =>
			path.join(
				home,
				l.product.engine.linuxProfileDir.replaceAll("{name}", name),
			);

		it("is the engine's own", () => {
			const expected = { firefox: `.${name}`, chromium: `.config/${name}` }[
				engine.name
			];
			expect(profileDir(tmp)).toBe(path.join(tmp, expected));
		});

		it("is created when missing, and kept when read-only", () => {
			l.pkgman.osName = "lin";
			const home = path.join(tmp, "user");
			fs.mkdirSync(home);
			expect(l.pkgman.ensureBrowserProfileDir({ HOME: home })).toBe(
				profileDir(home),
			);
			expect(fs.statSync(profileDir(home)).isDirectory()).toBe(true);
			fs.chmodSync(home, 0o500);
			fs.chmodSync(profileDir(home), 0o500);
			expect(l.pkgman.ensureBrowserProfileDir({ HOME: home })).toBe(
				profileDir(home),
			);
			fs.chmodSync(profileDir(home), 0o700);
		});

		it.each([
			false,
			true,
		])("is the launched build's, named after the old name: %s", (old) => {
			l.pkgman.osName = "lin";
			const home = path.join(tmp, "user");
			fs.mkdirSync(home);
			const product = old ? l.product.aliasProducts[0] : l.product;
			const executable = path.join(tmp, "build", product.launchFiles.lin);
			const expected = path.join(
				home,
				product.engine.linuxProfileDir.replaceAll("{name}", product.name),
			);
			expect(l.pkgman.ensureBrowserProfileDir({ HOME: home }, executable)).toBe(
				expected,
			);
			expect(fs.statSync(expected).isDirectory()).toBe(true);
		});

		it.skipIf(process.platform === "win32" || process.getuid?.() === 0)(
			"fails fast when it cannot be created",
			() => {
				l.pkgman.osName = "lin";
				const home = path.join(tmp, "user");
				fs.mkdirSync(home);
				fs.chmodSync(home, 0o500);
				expect(() => l.pkgman.ensureBrowserProfileDir({ HOME: home })).toThrow(
					ProfileDirectoryError,
				);
				expect(() => l.pkgman.ensureBrowserProfileDir({ HOME: home })).toThrow(
					new RegExp(
						`${l.product.title} requires .*${name}.*before.*read-only`,
					),
				);
			},
		);

		it("is not created on other platforms", () => {
			l.pkgman.osName = "mac";
			const home = path.join(tmp, "user");
			fs.mkdirSync(home);
			expect(l.pkgman.ensureBrowserProfileDir({ HOME: home })).toBeUndefined();
			expect(fs.existsSync(profileDir(home))).toBe(false);
		});

		it("falls back to the process HOME when the env mapping has none", () => {
			l.pkgman.osName = "lin";
			expect(l.pkgman.ensureBrowserProfileDir({})).toBe(profileDir(l.home));
		});

		it("is prepared by a fetch", async () => {
			l.pkgman.osName = "lin";
			l.multiversion.installVersioned = async () => true;
			const fetcher = Object.create(l.Fetcher.prototype);
			await fetcher.install();
			expect(fs.statSync(profileDir(l.home)).isDirectory()).toBe(true);
		});
	});

	describe("the browser pin", () => {
		function setup(opts: {
			pin: object;
			installed: string[];
			config: Record<string, string>;
		}) {
			fs.mkdirSync(l.root, { recursive: true });
			fs.writeFileSync(path.join(l.root, ".0.5_FLAG"), "");
			fs.writeFileSync(path.join(l.root, "repo_cache.json"), "{}");
			fs.writeFileSync(
				path.join(l.root, "config.json"),
				JSON.stringify(opts.config),
			);
			for (const spec of opts.installed) {
				const dash = spec.indexOf("-");
				const dir = path.join(l.root, "browsers", "official", spec);
				fs.mkdirSync(dir, { recursive: true });
				fs.writeFileSync(
					path.join(dir, "version.json"),
					JSON.stringify({
						version: spec.slice(0, dash),
						build: spec.slice(dash + 1),
					}),
				);
			}
			fs.writeFileSync(l.pinFile, JSON.stringify(opts.pin));
		}

		it("a launch uses the paired build even when another is marked active", () => {
			setup({
				pin: PIN,
				installed: ["156.0.1-beta.33", "157.0-beta.34"],
				config: { active_version: "browsers/official/157.0-beta.34" },
			});
			expect(l.multiversion.getActivePath()).toBe(
				path.join(l.root, "browsers/official/156.0.1-beta.33"),
			);
			expect(l.pkgman.installedVerStr()).toBe("156.0.1-beta.33");
		});

		it("the paired build leaves active_version to the launcher that reads it", () => {
			// An old install of the launcher that has no pin shares this folder
			// and launches whatever active_version names (camoucore#101).
			const theirs = "browsers/official/156.0.1-beta.33";
			const paired = "browsers/official/157.0-beta.34";
			setup({
				pin: {
					...PIN,
					version: "157.0",
					build: "beta.34",
					tag: "v157.0-beta.34",
				},
				installed: ["156.0.1-beta.33", "157.0-beta.34"],
				config: { active_version: theirs },
			});
			const mv = l.multiversion;
			const active = () =>
				mv
					.listInstalled()
					.filter((v) => v.isActive)
					.map((v) => v.relativePath);
			expect(mv.getActivePath()).toBe(path.join(l.root, paired));
			mv.setActive(paired); // what an install does
			expect(mv.loadConfig()).toEqual({ active_version: theirs });
			// The CLI still shows the build a launch uses.
			expect(active()).toEqual([paired]);
			// Without a pin deciding, active_version does.
			mv.saveConfig({ channel: "official/stable" });
			mv.setActive(theirs);
			expect(active()).toEqual([theirs]);
		});

		it("a newer build is not used when the paired one is missing", () => {
			setup({ pin: PIN, installed: ["157.0-beta.34"], config: {} });
			expect(l.multiversion.getActivePath()).toBeNull();
			expect(() => l.pkgman.installedVerStr()).toThrow(NotInstalled);
			expect(() => l.pkgman.installedVerStr()).toThrow(/156\.0\.1-beta\.33/);
			expect(() => l.pkgman.browserPath()).toThrow(
				new RegExp(
					`the browser this ${name} release pairs with.*\`${name} fetch\``,
				),
			);
		});

		it("an explicit choice is kept and warned about once", () => {
			setup({
				pin: PIN,
				installed: ["156.0.1-beta.33", "157.0-beta.34"],
				config: {
					channel: "official/stable",
					active_version: "browsers/official/157.0-beta.34",
				},
			});
			expect(l.multiversion.getActivePath()).toBe(
				path.join(l.root, "browsers/official/157.0-beta.34"),
			);
			expect(l.pkgman.installedVerStr()).toBe("157.0-beta.34");
			l.pkgman.installedVerStr();
			expect(warned).toHaveLength(1);
			expect(warned[0]).toContain("v156.0.1-beta.33");
		});

		it("an explicit choice of the paired build does not warn", () => {
			setup({
				pin: PIN,
				installed: ["156.0.1-beta.33"],
				config: {
					pinned: "156.0.1-beta.33",
					channel: "official/prerelease",
					active_version: "browsers/official/156.0.1-beta.33",
				},
			});
			expect(l.pkgman.installedVerStr()).toBe("156.0.1-beta.33");
			expect(warned).toEqual([]);
		});

		it("without a pin the channel logic is unchanged", () => {
			setup({
				pin: {},
				installed: ["156.0.1-beta.33", "157.0-beta.34"],
				config: { active_version: "browsers/official/157.0-beta.34" },
			});
			expect(l.multiversion.getActivePath()).toBe(
				path.join(l.root, "browsers/official/157.0-beta.34"),
			);
		});

		it.each([
			[{}, false],
			[{ channel: "official/stable" }, true],
		])("with config %j the fetcher accepts only the paired asset unless chosen otherwise", (config, acceptsNewer) => {
			setup({ pin: PIN, installed: [], config });
			const fetcher = Object.create(l.Fetcher.prototype);
			fetcher.repoConfig = l.RepoConfig.getDefault();
			fetcher.pattern = fetcher.repoConfig.buildPattern("lin", "x86_64");
			const asset = (version: string, build: string) => ({
				name: `${name}-${version}-${build}-lin.x86_64.zip`,
				browser_download_url: `https://example.invalid/${version}-${build}.zip`,
			});
			expect(
				fetcher.checkAsset(asset("156.0.1", "beta.33"), { prerelease: true }),
			).not.toBeNull();
			const newer = fetcher.checkAsset(asset("157.0", "beta.34"), {
				prerelease: false,
			});
			expect(newer !== null).toBe(acceptsNewer);
		});

		it.each([
			["lin", false],
			["win", false],
			["mac", false],
			["lin", true],
			["win", true],
			["mac", true],
		] as const)("the browser option launches the selected build's %s executable (old name: %s)", (osName, old) => {
			setup({ pin: PIN, installed: ["152.0.4-beta.31"], config: {} });
			l.pkgman.osName = osName;
			const dir = path.join(l.root, "browsers", "official", "152.0.4-beta.31");
			// A build made before a rename is named after the launcher's old name.
			const product = old ? l.product.aliasProducts[0] : l.product;
			const own = product.name;
			const executable = {
				lin: { firefox: `${own}-bin`, chromium: own }[engine.name],
				win: `${own}.exe`,
				mac: `${product.title}.app/Contents/MacOS/${own}`,
			}[osName];
			const exe = path.join(dir, executable);
			fs.mkdirSync(path.dirname(exe), { recursive: true });
			fs.writeFileSync(exe, "");
			expect(l.pkgman.selectedLaunchPath("beta.31")).toBe(exe);
			expect(warned[0]).toContain("selected explicitly");
		});

		it("the browser option refuses a build it cannot drive, or does not know", () => {
			setup({ pin: PIN, installed: ["152.0.4-beta.31"], config: {} });
			fs.writeFileSync(
				path.join(l.root, "browsers/official/152.0.4-beta.31/version.json"),
				JSON.stringify({
					version: "152.0.4",
					build: "beta.31",
					interface: 1_000,
				}),
			);
			expect(() => l.pkgman.selectedLaunchPath("beta.31")).toThrow(
				UnsupportedVersion,
			);
			expect(() => l.pkgman.selectedLaunchPath("beta.99")).toThrow(
				`\`${name} list\``,
			);
		});
	});
});
