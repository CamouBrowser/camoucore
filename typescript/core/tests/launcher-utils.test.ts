/**
 * core/src/launcher/utils.ts: the engine-independent pieces of a launch. The
 * virtual display's tie to the browser is in gpudisplay.test.ts.
 *
 * Twin of python/core/tests/test_launcher_utils.py.
 */
import { describe, expect, it } from "vitest";
import { InvalidPropertyType } from "../src/exceptions.js";
import {
	isDomainSet,
	mergeInto,
	validateTimezone,
} from "../src/launcher/utils.js";
import { pyRepr } from "../src/pycompat.js";

describe("launch config helpers", () => {
	it("merges only missing keys", () => {
		const target: Record<string, any> = { a: 1 };
		mergeInto(target, { a: 2, b: 3 });
		expect(target).toEqual({ a: 1, b: 3 });
	});

	it("reads a trailing dot or colon as a prefix", () => {
		const config = {
			"navigator.platform": "Win32",
			"geolocation:latitude": 1.0,
			timezone: "UTC",
		};
		expect(isDomainSet(config, "navigator.")).toBe(true);
		expect(isDomainSet(config, "geolocation:")).toBe(true);
		expect(isDomainSet(config, "timezone")).toBe(true);
		expect(isDomainSet(config, "navigator")).toBe(false);
		expect(isDomainSet(config, "screen.", "window.")).toBe(false);
	});
});

describe("validateTimezone", () => {
	it.each([
		"UTC",
		"Europe/Paris",
		"Asia/Calcutta",
		"America/Argentina/Buenos_Aires",
		"US/Pacific",
		"EST",
		"GMT+5",
		"gmt-11",
		"GMT+05:30",
		"GMT-0330",
	])("passes %j, which the browser knows", (zone) => {
		validateTimezone(zone);
	});

	it.each([
		"",
		"Mars/Base",
		"utc",
		"europe/paris",
		" Europe/Paris",
		"UTC\n",
		"UTC+3",
		"+05:00",
		"GMT+24",
		"GMT+5:60",
		"Factory",
		"Etc/Unknown",
	])("names %j, which the browser does not know", (zone) => {
		expect(() => validateTimezone(zone)).toThrow(InvalidPropertyType);
		expect(() => validateTimezone(zone)).toThrow(pyRepr(zone));
	});

	// Fails when timezones.json is older than Node's tzdata: refresh it.
	it("knows every zone Node's ICU lists", () => {
		for (const zone of Intl.supportedValuesOf("timeZone")) {
			validateTimezone(zone);
		}
	});
});
