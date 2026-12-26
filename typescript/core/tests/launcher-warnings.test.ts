/**
 * Twin of python/core/tests/test_launcher_warnings.py: a launcher's messages
 * are camoucore's shared ones in its title, then its own.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { BrowserNotInstalled } from "../src/exceptions.js";
import { FallbackWarning, LauncherWarnings } from "../src/launcher/warnings.js";
import { CHROMIUM, FIREFOX, Product } from "../src/product.js";
import { recordWarnings } from "../src/warnings.js";

/** The installed wrapper's version (wrapperVersion). */
const state = vi.hoisted(() => ({ wrapper: null as string | null }));

vi.mock("../src/launcher/pkgman.js", async (load) => ({
	...(await load<typeof import("../src/launcher/pkgman.js")>()),
	wrapperVersion: () => state.wrapper,
}));

beforeEach(() => {
	state.wrapper = null;
});

const OWN = {
	fallback:
		"{what} failed, so this identity uses {instead} instead.\nReport it with:\n{report}",
	own_message: "Only {title_kept} here.",
};

const PRODUCTS = [
	new Product("camoutestfox", "Camoutestfox", FIREFOX),
	new Product("camoutestwolf", "Camoutestwolf", CHROMIUM),
];

function messages(
	product: Product,
	installedVersion: () => string = () => "1.0",
	own: Record<string, string> = OWN,
) {
	return new LauncherWarnings(product, {
		loadOwn: () => own,
		installedVersion,
		libraryVersion: "9.9.9",
	});
}

describe.each(PRODUCTS)("$name", (product) => {
	it("names the launcher in the shared messages", () => {
		const data = messages(product).loadWarnings();
		expect(data.locale).toBe(
			`Use the \`locale\` parameter in ${product.title} instead of setting the config manually.`,
		);
		expect(Object.values(data).join("")).not.toContain("{title}");
		expect(data.own_message).toBe("Only {title_kept} here.");
		expect(
			messages(product).warningText("own_message", { title_kept: "this" }),
		).toBe("Only this here.");
	});

	it("refuses a message worded twice", () => {
		expect(() =>
			messages(product, undefined, { ...OWN, locale: "again" }).loadWarnings(),
		).toThrow(/locale/);
	});

	it.each([
		["150.0-beta.1", "150.0-beta.1"],
		[null, "not installed"],
	])("reports the launcher and its browser (%s) in a fallback", async (installed, reported) => {
		class Fallback extends FallbackWarning {
			static override messages = messages(product, () => {
				if (installed === null) throw new BrowserNotInstalled("no browser");
				return installed;
			});
		}
		const { warnings } = await recordWarnings(() =>
			Fallback.warn(
				"Drawing fonts",
				"no fonts",
				new Error("fonts.json missing"),
				"seed 1",
			),
		);
		expect(warnings).toHaveLength(1);
		const [{ category, message }] = warnings;
		expect(category).toBe("FallbackWarning");
		expect(message).toMatch(
			/^Drawing fonts failed, so this identity uses no fonts instead\.\nReport it with:\n/,
		);
		expect(message).not.toContain(`    ${product.name}: `);
		expect(message).toContain("    camoucore: 9.9.9 (npm)\n");
		expect(message).toContain(`    browser: ${reported}\n`);
		expect(message).toContain("    error: Error: fonts.json missing\n");
		expect(message.endsWith("    identity: seed 1")).toBe(true);
	});

	// The launcher's line is the package the user installed, not camoucore (#63).
	it("names the installed package and camoucore apart in a fallback", async () => {
		state.wrapper = "0.5.11";
		class Fallback extends FallbackWarning {
			static override messages = messages(product);
		}
		const { warnings } = await recordWarnings(() =>
			Fallback.warn(
				"Drawing fonts",
				"no fonts",
				new Error("fonts.json missing"),
			),
		);
		expect(warnings[0].message).toContain(
			`    ${product.name}: 0.5.11 (npm)\n    camoucore: 9.9.9 (npm)\n`,
		);
	});
});
