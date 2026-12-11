/**
 * This launcher's binding of core/src/launcher/pkgman.ts: its CONSTRAINTS,
 * its repos.yml, its pin and its fpgen model directory. How builds are
 * ordered, found, fetched and resolved is camoucore's
 * (core/tests/launcher-pkgman.test.ts, launcher-multiversion.test.ts).
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FileNotFoundError } from "../src/exceptions.js";
import {
	LOCAL_DATA,
	loadDataFile,
	OS_ARCH_MATRIX,
	OS_NAME,
} from "../src/paths.js";
import { pkgmanDeps, RepoConfig, Version } from "../src/pkgman.js";

describe("this launcher's Version", () => {
	it("accepts builds inside the supported range", () => {
		// CONSTRAINTS is alpha.1 <= v < 1, with no Playwright floor: Camouwolf is
		// driven over CDP.
		const saved = pkgmanDeps.resolvedPlaywrightVersion;
		try {
			pkgmanDeps.resolvedPlaywrightVersion = () => [1, 60, 0];
			expect(new Version("beta.28").isSupported()).toBe(true);
			expect(new Version("alpha.1").isSupported()).toBe(true);
			pkgmanDeps.resolvedPlaywrightVersion = () => [1, 62, 0];
			expect(new Version("beta.28").isSupported()).toBe(true);
			expect(new Version("beta.30").isSupported()).toBe(true);
			expect(new Version("1").isSupported()).toBe(false);
		} finally {
			pkgmanDeps.resolvedPlaywrightVersion = saved;
		}
	});

	it("reads version.json like the Python twin (release/tag win over build)", () => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), "camouwolf-vj-"));
		try {
			const write = (data: object) =>
				fs.writeFileSync(path.join(dir, "version.json"), JSON.stringify(data));
			write({ version: "1.0", build: "beta.1" });
			expect(Version.fromPath(dir).fullString).toBe("1.0-beta.1");
			write({ version: "1.0", build: "beta.1", release: "beta.2" });
			expect(Version.fromPath(dir).build).toBe("beta.2");
			write({ version: "1.0", tag: "beta.3" });
			expect(Version.fromPath(dir).build).toBe("beta.3");
			fs.rmSync(path.join(dir, "version.json"));
			expect(() => Version.fromPath(dir)).toThrow(FileNotFoundError);
		} finally {
			fs.rmSync(dir, { recursive: true, force: true });
		}
	});
});

describe("RepoConfig", () => {
	it("parses the comma-separated fallback repo list", () => {
		const official = RepoConfig.findByName("Official");
		expect(official).toBeDefined();
		expect(official?.repos).toEqual(["CamouBrowser/camouwolf"]);
		expect(
			RepoConfig.fromEntry({
				repo: "a/b, c/d",
				name: "Two",
				pattern: "{name}.zip",
			}).repos,
		).toEqual(["a/b", "c/d"]);
		expect(official?.repo).toBe("CamouBrowser/camouwolf");
	});

	it("defaults to the repo named in the config", () => {
		expect(RepoConfig.getDefaultName()).toBe("Official");
		expect(RepoConfig.getDefault().name).toBe("Official");
	});

	it("builds an asset regex that captures name/version/build", () => {
		const config = RepoConfig.getDefault();
		const pattern = config.buildPattern("lin", "x86_64");
		const match = pattern.exec("camouwolf-152.0.4-beta.28-lin.x86_64.zip");
		expect(match?.groups?.version).toBe("152.0.4");
		expect(match?.groups?.build).toBe("beta.28");
	});

	it("does not match another platform's asset", () => {
		const pattern = RepoConfig.getDefault().buildPattern("lin", "x86_64");
		expect(pattern.exec("camouwolf-152.0.4-beta.28-win.x86_64.zip")).toBeNull();
	});

	it("applies the stable channel's build floor", () => {
		const official = RepoConfig.getDefault();
		// Official pins stable to beta.1+; prerelease is unbounded.
		expect(official.isVersionSupported(new Version("beta.28"), false)).toBe(
			true,
		);
		expect(official.isVersionSupported(new Version("alpha.9"), false)).toBe(
			false,
		);
		expect(official.isVersionSupported(new Version("alpha.1"), true)).toBe(
			true,
		);
	});

	it("treats a repo with no browser constraints as unbounded", () => {
		const bare = RepoConfig.fromEntry({
			repo: "a/b",
			name: "Bare",
			pattern: "{name}.zip",
		});
		expect(bare.isVersionSupported(new Version("beta.1"), false)).toBe(true);
	});
});

describe("platform matrix", () => {
	it("knows the arches the current OS ships", () => {
		expect(OS_ARCH_MATRIX[OS_NAME].length).toBeGreaterThan(0);
	});
});

describe("the fpgen model directory", () => {
	/** fpgen's model directory once paths.ts is imported with this env. */
	async function modelDirWith(env: string): Promise<[string, string]> {
		vi.stubEnv("CAMOUWOLF_FPGEN_DATA", env);
		vi.resetModules();
		const { INSTALL_DIR } = await import("../src/paths.js");
		const { modelDir } = await import("fpgen-js");
		return [modelDir(), INSTALL_DIR];
	}

	afterEach(() => {
		vi.unstubAllEnvs();
		vi.resetModules();
	});

	it("is fpgen/ in the Camouwolf cache", async () => {
		const [dir, installDir] = await modelDirWith("");
		expect(dir).toBe(path.join(installDir, "fpgen"));
	});

	it("is $CAMOUWOLF_FPGEN_DATA when set", async () => {
		const env = path.join(os.tmpdir(), "camouwolf-fpgen-data");
		expect((await modelDirWith(env))[0]).toBe(env);
	});
});

describe("repos.yml", () => {
	it("is the file the Python package ships", () => {
		const shipped = fs.readFileSync(
			path.join(import.meta.dirname, "../../../python/camouwolf/src/repos.yml"),
			"utf-8",
		);
		const ours = fs.readFileSync(path.join(LOCAL_DATA, "repos.yml"), "utf-8");
		expect(ours).toBe(shipped);
		expect(loadDataFile("repos.yml").default.browser).toBe("Official");
	});
});

it("the checked-in pin is empty: only the release workflow writes one", () => {
	const file = path.resolve(
		__dirname,
		"../../../python/camouwolf/src/browser-pin.json",
	);
	expect(JSON.parse(fs.readFileSync(file, "utf-8"))).toEqual({});
});
