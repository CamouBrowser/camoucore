/**
 * The `humanize` setting (core/src/launcher/humanize.ts): myuri(), with the
 * parts it is passed, or raw() per channel, a seed and myuri's settings. Twin
 * of python/core/tests/test_humanize.py.
 */
import { describe, expect, it } from "vitest";
import { ValueError } from "../src/exceptions.js";
import { Humanizer, myuri, raw } from "../src/launcher/humanize.js";
import { PRODUCT } from "./launcher.js";

const HUMANIZE = new Humanizer(PRODUCT, () => ({}));
const { normalize } = HUMANIZE;
const noop = () => undefined;

describe("the keyboard's wpm", () => {
	it("becomes the typing setting, beside the other settings", () => {
		const { engines, settings } = normalize({
			keyboard: myuri({ type: noop, wpm: 70 }),
			settings: { typing: { mistakeMultiplier: 0 } },
		});
		expect(engines.keyboard).toEqual(myuri({ type: noop }));
		expect(settings).toEqual({ typing: { mistakeMultiplier: 0, wpm: 70 } });
		expect(
			normalize({ keyboard: { engine: "myuri", options: { wpm: 70 } } })
				.settings,
		).toEqual({ typing: { wpm: 70 } });
	});

	it("is given once", () => {
		expect(() =>
			normalize({
				keyboard: myuri({ wpm: 70 }),
				settings: { typing: { wpm: 90 } },
			}),
		).toThrow("typing speed is given twice");
	});

	it("is not a part of another channel", () => {
		expect(() =>
			normalize({ mouse: { engine: "myuri", options: { wpm: 70 } } }),
		).toThrow("myuri({ wpm }) is not a mouse part");
	});
});

describe("messages", () => {
	it("name the launcher", () => {
		expect(() => normalize(1.5)).toThrow(ValueError);
		expect(() => normalize(1.5)).toThrow(
			"Pass True, or myuri() or raw() per channel (camoutest.humanize)",
		);
		expect(() => normalize({ mouse: "cursory", keyboard: raw() })).toThrow(
			"(camoutest.humanize)",
		);
	});
});
