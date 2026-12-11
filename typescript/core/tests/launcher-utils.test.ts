/**
 * core/src/launcher/utils.ts: the engine-independent pieces of a launch. The
 * virtual display's tie to the browser is in gpudisplay.test.ts.
 *
 * Twin of python/core/tests/test_launcher_utils.py.
 */
import { describe, expect, it } from "vitest";
import { isDomainSet, mergeInto } from "../src/launcher/utils.js";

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
