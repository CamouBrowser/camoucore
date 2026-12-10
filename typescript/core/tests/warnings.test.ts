/**
 * Warnings name launch options as a JavaScript caller writes them. The
 * messages are shared with the Python launchers, whose callers pass keyword
 * arguments (persistent_context=True); an npm caller passes the same
 * snake_case keys in an object (persistent_context: true).
 */
import { describe, expect, it } from "vitest";
import {
	jsOptionSyntax,
	LeakWarning,
	recordWarnings,
	warn,
} from "../src/warnings.js";

describe("a warning's options", () => {
	it("are written as JavaScript writes them", () => {
		expect(
			jsOptionSyntax(
				"Pass persistent_context=True with a user_data_dir, or `canvas_noise=False`.",
			),
		).toBe(
			"Pass persistent_context: true with a user_data_dir, or `canvas_noise: false`.",
		);
		expect(jsOptionSyntax("geoip='123.45.67.89' or proxy=None")).toBe(
			'geoip: "123.45.67.89" or proxy: null',
		);
		// Not an option: no value, or a longer word.
		expect(jsOptionSyntax("user_data_dir=. x=Truex")).toBe(
			"user_data_dir=. x=Truex",
		);
	});

	it("reach the caller that way", async () => {
		const { warnings } = await recordWarnings(() => {
			warn("Pass persistent_context=True.");
			LeakWarning.warn("Leaky.", false);
		});
		expect(warnings.map((w) => w.message)).toEqual([
			"Pass persistent_context: true.",
			"Leaky.\nIf this is intentional, pass `i_know_what_im_doing: true`.",
		]);
	});
});
