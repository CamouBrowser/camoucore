/**
 * core/src/launcher/multiversion.ts for a Firefox and a Chromium launcher
 * (launchers.ts): ordering is Python's (code-point string comparison, not
 * locale collation), the install scan and specifier lookup, removal
 * bookkeeping, and the install itself. Twin of
 * python/core/tests/test_multiversion.py.
 */
import { createHash } from "node:crypto";
import * as fs from "node:fs";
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
		const zip = new AdmZip();
		for (const [file, data] of Object.entries(files)) {
			zip.addFile(file, Buffer.from(data));
		}
		const archive = zip.toBuffer();
		const sha256 = createHash("sha256").update(archive).digest("hex");

		class Fetcher extends l.Fetcher {
			static override async downloadFile(file: Writable): Promise<void> {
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
		expect(await fetcher.install()).toBe(true);

		const folder = path.join(
			l.root,
			"browsers",
			"official",
			`152.0.4-beta.30-${sha256.slice(0, 8)}`,
		);
		expect(fs.readdirSync(folder).sort()).toEqual(
			[...expected, "version.json"].sort(),
		);
		expect(
			JSON.parse(fs.readFileSync(path.join(folder, "version.json"), "utf-8"))
				.sha256,
		).toBe(sha256);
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
			fs.existsSync(
				path.join(l.multiversion.browsersDir, "example", "152.0.4-beta.99"),
			),
		).toBe(false);
	});
});
