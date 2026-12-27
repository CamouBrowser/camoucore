/**
 * Twin of python/core/tests/test_product.py: two launchers in one process keep
 * their own names, and a renamed launcher still finds what its old name set up.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import { VirtualDisplayNotSupported } from "../src/exceptions.js";
import { CHROMIUM, FIREFOX, Product } from "../src/product.js";
import { SCREEN_KEY, VirtualDisplay } from "../src/virtdisplay.js";

const FOX = new Product("camoufox", "Camoufox", FIREFOX);
const WOLF = new Product("camouwolf", "Camouwolf", CHROMIUM);

afterEach(() => {
	for (const product of [FOX, WOLF])
		delete process.env[product.envVar(SCREEN_KEY)];
});

it("gives each engine its own virtual screen", () => {
	expect(new VirtualDisplay(FOX).screen).toBe("1x1x24");
	expect(new VirtualDisplay(WOLF).screen).toBe("3840x2160x24");
});

it("reads only the launcher's own environment", () => {
	process.env.CAMOUWOLF_VIRTUAL_DISPLAY_SIZE = "1920x1080";
	expect(new VirtualDisplay(WOLF).screen).toBe("1920x1080x24");
	expect(new VirtualDisplay(FOX).screen).toBe("1x1x24");
});

it("names the launcher's variable in a bad override's error", () => {
	process.env.CAMOUFOX_VIRTUAL_DISPLAY_SIZE = "big";
	expect(() => new VirtualDisplay(FOX)).toThrow(
		new VirtualDisplayNotSupported(
			"CAMOUFOX_VIRTUAL_DISPLAY_SIZE must look like '1920x1080' or '1920x1080x24', got 'big'",
		),
	);
});

it("keeps a cache directory per launcher", () => {
	expect(FOX.cacheDir.endsWith("camoufox")).toBe(true);
	expect(WOLF.cacheDir.endsWith("camouwolf")).toBe(true);
});

it("fits only a display nobody sized", () => {
	const drawn = new VirtualDisplay(WOLF);
	drawn.fit(2880, 1800);
	expect(drawn.screen).toBe("2880x1800x24");

	const chosen = new VirtualDisplay(WOLF, false, "1920x1080x24");
	chosen.fit(2880, 1800);
	expect(chosen.screen).toBe("1920x1080x24");

	process.env.CAMOUWOLF_VIRTUAL_DISPLAY_SIZE = "1600x900";
	const fixed = new VirtualDisplay(WOLF);
	fixed.fit(2880, 1800);
	expect(fixed.screen).toBe("1600x900x24");
});

const CAT = new Product("camoucat", "Camoucat", FIREFOX, ["camoufox"]);

it("is the launcher under its old name for each alias", () => {
	expect(CAT.names).toEqual(["camoucat", "camoufox"]);
	const [old] = CAT.aliasProducts;
	expect([old.name, old.title, old.aliases]).toEqual([
		"camoufox",
		"Camoufox",
		[],
	]);
	expect(old.launchFiles.lin).toBe("camoufox-bin");
	expect(old.macApp).toBe("Camoufox.app");
});

it("reads the new variable first, and the old one when it is not set", () => {
	delete process.env.CAMOUCAT_GPU;
	process.env.CAMOUFOX_GPU = "old";
	try {
		expect(CAT.getenv("GPU")).toBe("old");
		process.env.CAMOUCAT_GPU = "new";
		expect(CAT.getenv("GPU")).toBe("new");
		// Messages name the new one.
		expect(CAT.envVar("GPU")).toBe("CAMOUCAT_GPU");
	} finally {
		delete process.env.CAMOUCAT_GPU;
		delete process.env.CAMOUFOX_GPU;
	}
});

it.runIf(process.platform === "linux").each([
	["XDG_CACHE_HOME", "cacheDir"],
	["XDG_CONFIG_HOME", "configDir"],
] as const)(
	"keeps using an install made under the old name (%s)",
	(variable, attribute) => {
		const base = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-dirs-"));
		const saved = process.env[variable];
		process.env[variable] = base;
		try {
			// Nothing yet: a new install goes under the new name.
			expect(CAT[attribute]).toBe(path.join(base, "camoucat"));
			fs.mkdirSync(path.join(base, "camoufox"));
			expect(CAT[attribute]).toBe(path.join(base, "camoufox"));
			// Once the new name's folder exists, it wins.
			fs.mkdirSync(path.join(base, "camoucat"));
			expect(CAT[attribute]).toBe(path.join(base, "camoucat"));
		} finally {
			if (saved === undefined) delete process.env[variable];
			else process.env[variable] = saved;
			fs.rmSync(base, { recursive: true, force: true });
		}
	},
);

/**
 * The browser, named after the launcher, creates its own cache folder under the
 * new name on its first run. An install under the old name (marked by the
 * versioned layout's flag) stays the install: switching to the browser's folder
 * deleted it as pre-versioned data and downloaded the browser again.
 */
it.runIf(process.platform === "linux")(
	"keeps an install when the browser creates its own cache folder",
	() => {
		const base = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-dirs-"));
		const saved = process.env.XDG_CACHE_HOME;
		process.env.XDG_CACHE_HOME = base;
		try {
			const old = path.join(base, "camoufox");
			fs.mkdirSync(old);
			fs.writeFileSync(path.join(old, ".0.5_FLAG"), "");
			fs.mkdirSync(path.join(base, "camoucat", "startupCache"), {
				recursive: true,
			});
			expect(CAT.cacheDir).toBe(old);
			// An install under the new name wins once it is one.
			fs.writeFileSync(path.join(base, "camoucat", ".0.5_FLAG"), "");
			expect(CAT.cacheDir).toBe(path.join(base, "camoucat"));
		} finally {
			if (saved === undefined) delete process.env.XDG_CACHE_HOME;
			else process.env.XDG_CACHE_HOME = saved;
			fs.rmSync(base, { recursive: true, force: true });
		}
	},
);
