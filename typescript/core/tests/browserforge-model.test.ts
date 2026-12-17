import { describe, expect, it } from "vitest";
import { generate } from "../src/browserforge-model.js";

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
});
