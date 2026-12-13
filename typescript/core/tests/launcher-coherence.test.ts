/**
 * core/src/launcher/coherence.ts: the rule machinery a launcher binds its
 * rules to, and the screen rules every engine shares. A launcher's own rules
 * are its coherence.test.ts.
 *
 * Twin of python/core/tests/test_launcher_coherence.py.
 */
import { describe, expect, it } from "vitest";
import {
	Coherence,
	changed,
	checkAvailBounds,
	checkScreenShape,
	type Rule,
	repairAvailBounds,
	repairScreenOrientation,
	screenIsImplausible,
} from "../src/launcher/coherence.js";

const RULES: Rule[] = [
	{
		name: "depth",
		check: (config) => {
			const depth = config["screen.colorDepth"];
			return depth !== undefined && depth !== 24 ? `colorDepth ${depth}` : null;
		},
		repair: (config) => {
			config["screen.colorDepth"] = 24;
			config["screen.pixelDepth"] = 24;
		},
		adjusts: ["screen.pixelDepth"],
	},
	{ name: "screen-shape", check: checkScreenShape, repair: null },
	{ name: "avail-bounds", check: checkAvailBounds, repair: repairAvailBounds },
];
const COHERENCE = new Coherence(RULES);

describe("the coherence machinery", () => {
	it("names each broken rule in order", () => {
		const config = {
			"screen.colorDepth": 32,
			"screen.width": 800,
			"screen.height": 600,
		};
		expect(COHERENCE.validate(config, "win")).toEqual([
			{ rule: "depth", detail: "colorDepth 32", kept: [] },
			{
				rule: "screen-shape",
				detail: "screen 800x600 is smaller than any current desktop panel",
				kept: [],
			},
		]);
	});

	it("repairs what is determined and reports the rest", () => {
		const config: Record<string, any> = {
			"screen.colorDepth": 32,
			"screen.width": 1080,
			"screen.height": 1920,
			"screen.availWidth": 1200,
			"screen.availHeight": 1880,
		};
		const left = COHERENCE.apply(config, "win");
		expect(config["screen.colorDepth"]).toBe(24);
		expect(config["screen.pixelDepth"]).toBe(24);
		expect(config["screen.availWidth"]).toBe(1080);
		expect(left.map((v) => [v.rule, v.kept])).toEqual([["screen-shape", []]]);
	});

	it("keeps a caller's value and reports it", () => {
		const config = { "screen.colorDepth": 32 };
		const left = COHERENCE.apply(config, "win", new Set(["screen.colorDepth"]));
		expect(config).toEqual({ "screen.colorDepth": 32 });
		expect(left.map((v) => [v.rule, v.kept])).toEqual([
			["depth", ["screen.colorDepth"]],
		]);
	});

	it("keeps a caller's adjusted key and still repairs", () => {
		const config = { "screen.colorDepth": 32, "screen.pixelDepth": 30 };
		expect(
			COHERENCE.apply(config, "win", new Set(["screen.pixelDepth"])),
		).toEqual([]);
		expect(config).toEqual({
			"screen.colorDepth": 24,
			"screen.pixelDepth": 30,
		});
	});

	it("moves an available area that runs past the screen onto it", () => {
		// A secondary monitor's recording: its available area starts at 1920
		// on the desktop, past the 2560-wide screen the identity places at 0,0.
		const config: Record<string, unknown> = {
			"screen.width": 2560,
			"screen.height": 1440,
			"screen.availLeft": 1920,
			"screen.availTop": 1500,
			"screen.availWidth": 2512,
			"screen.availHeight": 1400,
		};
		expect(checkAvailBounds(config, "win")).toBe(
			"screen.availLeft 1920 + availWidth 2512 runs past screen.width 2560",
		);
		repairAvailBounds(config, "win");
		expect([config["screen.availLeft"], config["screen.availTop"]]).toEqual([
			48, 40,
		]);
		expect(checkAvailBounds(config, "win")).toBeNull();
	});

	it("moves an available area that starts before the screen onto it", () => {
		// A monitor left of the primary one: its desktop offset is negative.
		const config: Record<string, unknown> = {
			"screen.width": 1920,
			"screen.height": 1080,
			"screen.availLeft": -1920,
			"screen.availTop": -40,
			"screen.availWidth": 1920,
			"screen.availHeight": 1040,
		};
		expect(checkAvailBounds(config, "win")).toBe(
			"screen.availLeft -1920 starts before the screen",
		);
		repairAvailBounds(config, "win");
		expect([config["screen.availLeft"], config["screen.availTop"]]).toEqual([
			0, 0,
		]);
		expect(checkAvailBounds(config, "win")).toBeNull();
	});

	it("keeps an available area inset inside the screen", () => {
		const config: Record<string, unknown> = {
			"screen.width": 1920,
			"screen.height": 1080,
			"screen.availLeft": 72,
			"screen.availTop": 0,
			"screen.availWidth": 1848,
			"screen.availHeight": 1080,
		};
		expect(checkAvailBounds(config, "linux")).toBeNull();
	});

	it("names keys added, removed or changed", () => {
		expect(
			changed({ a: 1, b: 2 }, { a: 1, c: 3 }, new Set(["a", "b", "c"])),
		).toEqual(["b", "c"]);
	});

	it("turns a portrait screen with its available area", () => {
		const config = {
			"screen.width": 1080,
			"screen.height": 1920,
			"screen.availWidth": 1080,
			"screen.availHeight": 1880,
		};
		expect(screenIsImplausible(config)).toBe(true);
		expect(repairScreenOrientation(config)).toBe(true);
		expect(config).toEqual({
			"screen.width": 1920,
			"screen.height": 1080,
			"screen.availWidth": 1880,
			"screen.availHeight": 1080,
		});
		expect(screenIsImplausible(config)).toBe(false);
		expect(repairScreenOrientation(config)).toBe(false);
	});
});
