import { describe, expect, it } from "vitest";
import { generate, trace } from "../src/browserforge-model.js";

describe("BrowserForge launcher adapter", () => {
	it("returns the nested launcher shape", () => {
		const fingerprint = generate({ browser: "chrome", os: "windows" });
		expect(fingerprint.navigator.userAgent).toEqual(expect.any(String));
		expect(fingerprint.screen.width).toEqual(expect.any(Number));
		expect(fingerprint.navigator.hardwareConcurrency).toEqual(
			expect.any(Number),
		);
		expect(fingerprint.allFonts).toEqual(expect.any(Array));
	});

	it("draws and traces desktops only", () => {
		// The launchers are desktop browsers; BrowserForge also records Firefox on Android.
		const mobile = (ua: string) => /Mobile|Android|iPad/.test(ua);
		for (const browser of ["firefox", "chrome"]) {
			const agents = Array.from(
				{ length: 300 },
				() => generate({ browser }).navigator.userAgent as string,
			);
			expect(agents.filter(mobile)).toEqual([]);
			const traced = trace("navigator.userAgent", { browser }).map(
				(r) => r.value as string,
			);
			expect(traced.length).toBeGreaterThan(0);
			expect(traced.filter(mobile)).toEqual([]);
		}
	});
});
