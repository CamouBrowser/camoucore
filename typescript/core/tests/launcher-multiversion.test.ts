/**
 * core/src/launcher/multiversion.ts for a Firefox and a Chromium launcher
 * (launchers.ts): ordering is Python's (code-point string comparison, not
 * locale collation), the install scan and specifier lookup, removal
 * bookkeeping, and the install itself. Twin of
 * python/core/tests/test_multiversion.py.
 */
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import * as os from "node:os";
import * as path from "node:path";
import type { Writable } from "node:stream";
import AdmZip from "adm-zip";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findInstall, latestPerBuild } from "../src/launcher/multiversion.js";
import { AvailableVersion } from "../src/launcher/pkgman.js";
import { bind, ENGINES, type TestLauncher } from "./launchers.js";

it("latestPerBuild keeps the newest asset per build, sorted like Python", () => {
	const v = (version: string, build: string, created_at: string) =>
		({ version, build, url: "", created_at }) as any;
	const out = latestPerBuild([
		v("152.0.4", "beta.9", "2026-01-01"),
		v("152.0.4", "beta.9", "2026-02-01"),
		v("152.0.4", "beta.30", "2026-03-01"),
		// Upper case sorts before lower case by code point; localeCompare would
		// interleave them.
		v("B", "x", "2026-01-01"),
		v("a", "x", "2026-01-01"),
	]);
	expect(out.map((x) => `${x.version}-${x.build}@${x.created_at}`)).toEqual([
		"a-x@2026-01-01",
		"B-x@2026-01-01",
		// Same version string: the tie falls to created_at, newest first.
		"152.0.4-beta.30@2026-03-01",
		"152.0.4-beta.9@2026-02-01",
	]);
});

describe.each(ENGINES)("%s", (name, engine) => {
	let tmp: string;
	let l: TestLauncher;
	let out: string[];

	beforeEach(() => {
		tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mv-"));
		l = bind(tmp, name, engine);
		fs.mkdirSync(l.home);
		vi.stubEnv("HOME", l.home);
		out = [];
		vi.spyOn(process.stdout, "write").mockImplementation((chunk) => {
			out.push(String(chunk));
			return true;
		});
	});

	afterEach(() => {
		vi.unstubAllEnvs();
		vi.restoreAllMocks();
		fs.rmSync(tmp, { recursive: true, force: true });
	});

	function addInstall(repo: string, folder: string, data: object) {
		const dir = path.join(l.multiversion.browsersDir, repo, folder);
		fs.mkdirSync(dir, { recursive: true });
		fs.writeFileSync(path.join(dir, "version.json"), JSON.stringify(data));
		return dir;
	}

	it("lists installs by repo then version, descending, and finds them", () => {
		const mv = l.multiversion;
		addInstall("official", "152.0.4-beta.29", {
			version: "152.0.4",
			build: "beta.29",
		});
		addInstall("official", "152.0.4-beta.30-3a7958c8", {
			version: "152.0.4",
			build: "beta.30",
			sha256: "3a7958c8ffff",
			prerelease: false,
		});
		addInstall("Zed", "1.0-alpha.1", { version: "1.0", build: "alpha.1" });
		fs.mkdirSync(path.join(mv.browsersDir, ".hidden", "x"), {
			recursive: true,
		});

		const installed = mv.listInstalled();
		expect(installed.map((v) => v.relativePath)).toEqual([
			"browsers/official/152.0.4-beta.30-3a7958c8",
			"browsers/official/152.0.4-beta.29",
			"browsers/Zed/1.0-alpha.1",
		]);
		expect(installed[0].version).toBeInstanceOf(l.Version);
		expect(installed[0].channelPath).toBe("official/stable/152.0.4-beta.30");
		expect(mv.findInstalledVersion("beta.29")).toBe(installed[1].path);
		expect(mv.findInstalledVersion("official/beta.30")).toBe(installed[0].path);
		expect(mv.findInstalledVersion("152.0.4-beta.30")).toBe(installed[0].path);
		expect(mv.findInstalledVersion("nope")).toBeNull();
	});

	it("auto-selects the first install when no channel or pin is set", () => {
		const mv = l.multiversion;
		const dir = addInstall("official", "152.0.4-beta.30", {
			version: "152.0.4",
			build: "beta.30",
		});
		expect(mv.getActivePath()).toBe(dir);
		expect(mv.loadConfig().active_version).toBe(
			"browsers/official/152.0.4-beta.30",
		);
		// With a channel set, nothing is auto-selected.
		mv.saveConfig({ channel: "official/stable" });
		expect(mv.getActivePath()).toBeNull();
	});

	it("writes config.json as orjson OPT_INDENT_2 does", () => {
		l.multiversion.saveConfig({ channel: "official/stable", pinned: "x" });
		expect(fs.readFileSync(l.multiversion.configFile, "utf-8")).toBe(
			'{\n  "channel": "official/stable",\n  "pinned": "x"\n}',
		);
	});

	it("removeVersion prunes empty parents and re-points the active version", () => {
		const mv = l.multiversion;
		const a = addInstall("official", "152.0.4-beta.30", {
			version: "152.0.4",
			build: "beta.30",
		});
		const b = addInstall("other", "1.0-beta.1", {
			version: "1.0",
			build: "beta.1",
		});
		mv.setActive("browsers/other/1.0-beta.1");

		expect(mv.removeVersion(b)).toBe(true);
		expect(fs.existsSync(path.dirname(b))).toBe(false);
		expect(mv.loadConfig().active_version).toBe(
			"browsers/official/152.0.4-beta.30",
		);

		expect(mv.removeVersion(a)).toBe(true);
		expect(fs.existsSync(mv.browsersDir)).toBe(false);
		expect(mv.loadConfig().active_version).toBeNull();
		expect(mv.removeVersion(a)).toBe(false);
	});

	it("finds a catalog item's install, legacy folders included", () => {
		addInstall("official", "152.0.4-beta.30-aaaaaaaa", {
			version: "152.0.4",
			build: "beta.30",
			sha256: "aaaaaaaa11",
		});
		addInstall("official", "152.0.4-beta.29", {
			version: "152.0.4",
			build: "beta.29",
		});
		const installed = l.multiversion.listInstalled();
		const find = (vb: string, sha?: string, count = 1) =>
			findInstall(vb, sha, installed, count)?.folderName ?? null;
		expect(find("152.0.4-beta.30", "aaaaaaaa11", 2)).toBe(
			"152.0.4-beta.30-aaaaaaaa",
		);
		expect(find("152.0.4-beta.30", "bbbbbbbb22", 2)).toBeNull();
		expect(find("152.0.4-beta.29")).toBe("152.0.4-beta.29");
		expect(find("152.0.4-beta.29", undefined, 2)).toBeNull();
	});

	it("an empty cache names the launcher's fetch", () => {
		l.multiversion.printTree();
		expect(out.join("")).toContain(`Run \`${name} fetch\` to install.`);
	});

	function zipOf(files: Record<string, string>): Buffer {
		const zip = new AdmZip();
		for (const [file, data] of Object.entries(files)) {
			zip.addFile(file, Buffer.from(data));
		}
		return zip.toBuffer();
	}

	/**
	 * A fetcher of `archive` as 152.0.4-beta.30, and the folder it installs to.
	 * `meanwhile` runs while it downloads: what another process does.
	 */
	function fetcherOf(
		archive: Buffer,
		meanwhile: () => Promise<void> = async () => {},
	) {
		const sha256 = createHash("sha256").update(archive).digest("hex");

		class Fetcher extends l.Fetcher {
			static override async downloadFile(file: Writable): Promise<void> {
				await meanwhile();
				file.write(archive);
			}
		}
		const fetcher = new Fetcher(
			undefined,
			new AvailableVersion({
				version: new l.Version("beta.30", "152.0.4"),
				url: "https://example.invalid/browser.zip",
				isPrerelease: false,
				sha256,
			}),
		);
		const folder = path.join(
			l.root,
			"browsers",
			"official",
			`152.0.4-beta.30-${sha256.slice(0, 8)}`,
		);
		return [fetcher, folder] as const;
	}

	it.each([
		// camoufox's zips hold the build's files at the root.
		[
			"flat",
			{ "browser-bin": "x", "application.ini": "y" },
			["application.ini", "browser-bin"],
		],
		// camouwolf's hold one <name>-<version>-<build>/ directory: its contents are the install.
		[
			"one directory",
			{ "top/browser-bin": "x", "top/lib.so": "y" },
			["browser-bin", "lib.so"],
		],
		// A macOS zip holding only the app bundle keeps it.
		["app bundle", { "Browser.app/Contents/Info.plist": "x" }, ["Browser.app"]],
	])("an install of a %s archive puts the build directly in its folder", async (_layout, files, expected) => {
		const [fetcher, folder] = fetcherOf(zipOf(files));
		expect(await fetcher.install()).toBe(true);
		expect(fs.readdirSync(folder).sort()).toEqual(
			[...expected, "version.json"].sort(),
		);
		expect(
			JSON.parse(
				fs.readFileSync(path.join(folder, "version.json"), "utf-8"),
			).sha256.slice(0, 8),
		).toBe(folder.slice(-8));
		expect(fs.existsSync(path.join(l.root, ".0.5_FLAG"))).toBe(true);
		expect(out.join("")).toContain(`Extracting ${l.product.title}: `);
		expect(out.join("")).toContain(
			`${l.product.title} v152.0.4-beta.30 installed.`,
		);
	});

	it("a failed write rejects, and the partial install is removed", async () => {
		// An 'error' event with no listener kills the process instead.
		class DiskFull extends l.Fetcher {
			static override async downloadFile(file: Writable): Promise<void> {
				file.write(Buffer.alloc(1024));
				file.destroy(
					Object.assign(new Error("ENOSPC: no space left"), {
						code: "ENOSPC",
					}),
				);
				await new Promise((r) => setTimeout(r, 20));
			}
		}
		// Skip the constructor: it would query GitHub.
		const fetcher = Object.create(DiskFull.prototype);
		const own = (value: unknown) => ({ value, configurable: true });
		Object.defineProperties(fetcher, {
			githubRepo: own("example/browser"),
			version: own("152.0.4"),
			build: own("beta.99"),
			verstr: own("152.0.4-beta.99"),
			url: own("https://example.invalid/browser.zip"),
			_selectedVersion: own(null),
		});

		await expect(l.multiversion.installVersioned(fetcher)).rejects.toThrow(
			/ENOSPC/,
		);
		expect(
			fs.readdirSync(path.join(l.multiversion.browsersDir, "example")),
		).toEqual([]);
	});

	const ARCHIVE = zipOf({ "top/browser-bin": "x", "top/lib.so": "y" });
	const files = (folder: string) => fs.readdirSync(folder).sort();
	const connectionLost = async () => {
		throw new Error("connection lost");
	};

	it("a launch during the first download leaves both with one good build", async () => {
		const [theirs, folder] = fetcherOf(ARCHIVE);
		l.pkgman.deps.newFetcher = async () => theirs;

		const [ours] = fetcherOf(ARCHIVE, async () => {
			expect(await l.pkgman.ensureInstalled()).toBe(folder);
			fs.writeFileSync(path.join(folder, "in-use"), "");
		});
		expect(await ours.install()).toBe(true);

		// The build that was finished first is the one that stays.
		expect(files(folder)).toEqual([
			"browser-bin",
			"in-use",
			"lib.so",
			"version.json",
		]);
		expect(files(path.dirname(folder))).toEqual([path.basename(folder)]);
		expect(l.pkgman.browserPath()).toBe(folder);
	});

	it("a failed install leaves another's finished build alone", async () => {
		const [theirs, folder] = fetcherOf(ARCHIVE);
		const [ours] = fetcherOf(ARCHIVE, async () => {
			await theirs.install();
			await connectionLost();
		});
		await expect(ours.install()).rejects.toThrow("connection lost");

		expect(files(folder)).toEqual(["browser-bin", "lib.so", "version.json"]);
		expect(files(path.dirname(folder))).toEqual([path.basename(folder)]);
	});

	it("replace swaps the build once the new one is ready", async () => {
		const [fetcher, folder] = fetcherOf(ARCHIVE);
		await fetcher.install();
		fs.writeFileSync(path.join(folder, "old"), "");

		const [failing] = fetcherOf(ARCHIVE, connectionLost);
		await expect(failing.install(true)).rejects.toThrow("connection lost");
		expect(files(folder)).toEqual([
			"browser-bin",
			"lib.so",
			"old",
			"version.json",
		]);

		await fetcher.install(true);
		expect(files(folder)).toEqual(["browser-bin", "lib.so", "version.json"]);
		expect(files(path.dirname(folder))).toEqual([path.basename(folder)]);
	});

	it("a replace that fails at the swap, and cannot put the old build back, keeps it", async () => {
		const [fetcher, folder] = fetcherOf(ARCHIVE);
		await fetcher.install();
		fs.writeFileSync(path.join(folder, "old"), "");
		// A virus scanner on Windows holds a file, of the new build and of the old one.
		const rename = fs.renameSync;
		const mock = vi
			.spyOn(fs.default, "renameSync")
			.mockImplementation((from, to) => {
				if (to === folder) throw new Error("EPERM");
				rename(from, to);
			});
		syncBuiltinESMExports();
		try {
			await expect(fetcher.install(true)).rejects.toThrow("EPERM");
		} finally {
			mock.mockRestore();
			syncBuiltinESMExports();
		}

		const kept = files(path.dirname(folder));
		expect(kept).toEqual([expect.stringMatching(/\.old$/)]);
		expect(files(path.join(path.dirname(folder), kept[0]))).toEqual([
			"browser-bin",
			"lib.so",
			"old",
			"version.json",
		]);
	});

	it("a killed install is not an install, and is removed a day later", async () => {
		const [fetcher, folder] = fetcherOf(ARCHIVE);
		// Unpacked in place, as launchers did before, and beside it, as they do now.
		fs.mkdirSync(folder, { recursive: true });
		fs.writeFileSync(path.join(folder, "half"), "");
		const data = { version: "152.0.4", build: "beta.30" };
		const abandoned = addInstall("official", ".abandoned", data);
		const yesterday = Date.now() / 1000 - 25 * 3600;
		fs.utimesSync(abandoned, yesterday, yesterday);
		addInstall("official", ".running", data);
		expect(l.multiversion.listInstalled()).toEqual([]);

		await fetcher.install();

		expect(files(folder)).toEqual(["browser-bin", "lib.so", "version.json"]);
		expect(files(path.dirname(folder))).toEqual([
			".running",
			path.basename(folder),
		]);
		expect(l.multiversion.listInstalled().map((v) => v.path)).toEqual([folder]);
	});

	const PIN = {
		tag: "v152.0.4-beta.30",
		repo: "o/r",
		repo_name: "Official",
		version: "152.0.4",
		build: "beta.30",
	};
	const pin = (data: object) =>
		fs.writeFileSync(l.pinFile, JSON.stringify(data));

	it("the paired build installs with the sha256 its package was released with", async () => {
		const sha256 = createHash("sha256").update(ARCHIVE).digest("hex");
		pin({ ...PIN, sha256: { "browser.zip": sha256 } });
		const [fetcher, folder] = fetcherOf(ARCHIVE);
		await fetcher.install();
		expect(files(folder)).toEqual(["browser-bin", "lib.so", "version.json"]);
	});

	it.each([
		// The release file was replaced: GitHub names the new file's digest, which matches it.
		["another", { "browser.zip": "0".repeat(64) }, "Checksum mismatch"],
		["no", { "another-system.zip": "0".repeat(64) }, "carries no sha256"],
		["not any", undefined, "carries no sha256"],
	])("the paired build is refused when its package has %s sha256 for it", async (_which, sha256, refused) => {
		pin({ ...PIN, sha256 });
		const [fetcher] = fetcherOf(ARCHIVE);
		await expect(fetcher.install()).rejects.toThrow(refused);
		expect(l.multiversion.listInstalled()).toEqual([]);
	});

	it("a build the package is not paired with needs no pinned sha256", async () => {
		pin({ ...PIN, tag: "v152.0.4-beta.31", build: "beta.31" });
		const [fetcher, folder] = fetcherOf(ARCHIVE);
		await fetcher.install();
		expect(fs.existsSync(folder)).toBe(true);
	});
});
