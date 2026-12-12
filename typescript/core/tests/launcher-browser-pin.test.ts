/**
 * Twin of python/core/tests/test_browser_pin.py: which pin a launcher reads,
 * and what it warns once it is paired with another build. A launcher's own
 * tests hold the launch and the fetcher to the pin.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { BrowserPins, readPin } from "../src/launcher/browser-pin.js";
import { CHROMIUM, FIREFOX, Product } from "../src/product.js";
import { recordWarnings } from "../src/warnings.js";

const PIN = {
	tag: "v156.0.1-beta.33",
	repo: "owner/browser",
	repo_name: "Official",
	version: "156.0.1",
	build: "beta.33",
};

const PRODUCTS = [
	new Product("camoutestfox", "Camoutestfox", FIREFOX, ["camoutestfoxalias"]),
	new Product("camoutestwolf", "Camoutestwolf", CHROMIUM, [
		"camoutestwolfalias",
	]),
];

let tmp: string;

beforeEach(() => {
	tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-pin-"));
});

afterEach(() => {
	fs.rmSync(tmp, { recursive: true, force: true });
});

it.each([
	"{}",
	'{"tag": null}',
	"",
	"not json",
])("an empty or unreadable pin (%j) pins nothing", (content) => {
	const f = path.join(tmp, "p.json");
	fs.writeFileSync(f, content);
	expect(readPin(f)).toBeNull();
	expect(readPin(path.join(tmp, "absent.json"))).toBeNull();
});

describe.each(PRODUCTS)("$name", (product) => {
	/**
	 * A project at `tmp/project` that the pin is resolved from, the driver's
	 * own pin at `tmp/driver-pin.json`, and, with `wrapperPin`, the browser
	 * repository's `<launcher>` package installed in its node_modules (with
	 * `aliasPin`, its wrapper under the launcher's alias).
	 */
	function project(opts: {
		wrapperPin?: object;
		aliasPin?: object;
		exportsPin?: boolean;
		ownPin?: object;
	}) {
		const own = path.join(tmp, "driver-pin.json");
		fs.writeFileSync(own, JSON.stringify(opts.ownPin ?? PIN));
		const root = path.join(tmp, "project");
		fs.mkdirSync(root);
		const pins = new BrowserPins(product, own, path.join(root, "index.js"));
		const install = (name: string, pin: object): string => {
			const pkg = path.join(root, "node_modules", name);
			fs.mkdirSync(path.join(pkg, `${name}_pin`), { recursive: true });
			const exports: Record<string, string> = { ".": "./index.js" };
			if (opts.exportsPin !== false)
				exports[`./${name}_pin/browser-pin.json`] =
					`./${name}_pin/browser-pin.json`;
			fs.writeFileSync(
				path.join(pkg, "package.json"),
				JSON.stringify({ name, version: "1.0.0", exports }),
			);
			const file = path.join(pkg, `${name}_pin`, "browser-pin.json");
			fs.writeFileSync(file, JSON.stringify(pin));
			return file;
		};
		const wrapper = opts.wrapperPin
			? install(product.name, opts.wrapperPin)
			: "";
		const alias = opts.aliasPin
			? install(product.aliases[0], opts.aliasPin)
			: "";
		return { pins, own, wrapper, alias };
	}

	it("reads the driver's own pin without the browser repository's package", () => {
		const { pins, own } = project({});
		expect(pins.pinFile()).toBe(own);
		expect(pins.loadPin()?.tag).toBe(PIN.tag);
	});

	it("lets the browser repository's pin win when its package is installed", () => {
		const { pins, wrapper } = project({
			wrapperPin: { ...PIN, tag: "v156.0.1-beta.40", build: "beta.40" },
		});
		expect(fs.realpathSync(pins.pinFile())).toBe(fs.realpathSync(wrapper));
		const pin = pins.loadPin();
		expect([pin?.tag, pin?.build]).toEqual(["v156.0.1-beta.40", "beta.40"]);
	});

	it("lets the pin of a wrapper published under an alias win", () => {
		const { pins, alias } = project({
			aliasPin: { ...PIN, tag: "v156.0.1-beta.40" },
		});
		expect(fs.realpathSync(pins.pinFile())).toBe(fs.realpathSync(alias));
		expect(pins.loadPin()?.tag).toBe("v156.0.1-beta.40");
	});

	it("reads the launcher's own name's wrapper before an alias's", () => {
		const { pins, wrapper } = project({
			ownPin: {},
			wrapperPin: { ...PIN, tag: "v1-own" },
			aliasPin: { ...PIN, tag: "v1-alias" },
		});
		expect(fs.realpathSync(pins.pinFile())).toBe(fs.realpathSync(wrapper));
	});

	it("lets a stamped alias pin win over an empty one under the launcher's name", () => {
		const { pins, alias } = project({
			ownPin: {},
			wrapperPin: {},
			aliasPin: PIN,
		});
		expect(fs.realpathSync(pins.pinFile())).toBe(fs.realpathSync(alias));
	});

	it("falls back to the driver's when the package does not export the pin", () => {
		const { pins, own } = project({ wrapperPin: PIN, exportsPin: false });
		expect(pins.pinFile()).toBe(own);
	});

	it("does not let an empty browser repository pin hide the driver's (camoufox#1186)", () => {
		// A development copy of the browser repository resolved ahead of the
		// installed package carries `{}`; the driver it runs was stamped with
		// the release CI tests, and that is what fetch must install.
		const { pins, own } = project({
			wrapperPin: {},
			ownPin: { ...PIN, tag: "v156.0.1-beta.40", build: "beta.40" },
		});
		expect(pins.pinFile()).toBe(own);
		expect(pins.effectivePin({})?.tag).toBe("v156.0.1-beta.40");
	});

	it("pins nothing when both pins are empty", () => {
		const { pins } = project({ wrapperPin: {}, ownPin: {} });
		expect(pins.loadPin()).toBeNull();
	});

	it.each([
		[{}, true],
		[{ channel: "official/stable" }, false],
		[{ pinned: "157.0-beta.34" }, false],
	])("an explicit choice unpins (%j)", (config, pinned) => {
		const { pins } = project({});
		expect(pins.effectivePin(config) !== null).toBe(pinned);
	});

	it("warns about an unpaired build once, in the launcher's words", async () => {
		const { pins } = project({});
		const { warnings } = await recordWarnings(() => {
			pins.warnIfUnpaired("Official", "157.0", "beta.34");
			pins.warnIfUnpaired("Official", "157.0", "beta.34");
			pins.warnIfUnpaired("official", "156.0.1", "beta.33");
		});
		expect(warnings.map((w) => w.message)).toEqual([
			"Launching official 157.0-beta.34, which you selected explicitly. " +
				`This ${product.name} release was built and tested with official 156.0.1-beta.33 ` +
				"(v156.0.1-beta.33); other builds may not be compatible. " +
				`Run \`${product.name} set --release\` to go back to the paired build.`,
		]);
	});
});
