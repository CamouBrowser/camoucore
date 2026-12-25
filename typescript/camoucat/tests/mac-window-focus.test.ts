/**
 * A headed launch on macOS leaves the app the user is in at the front
 * (daijro/camoucat#739). Twin of python/camoucat/tests/test_mac_window_focus.py.
 */
import * as fs from "node:fs";
import { afterAll, afterEach, describe, expect, it } from "vitest";
import {
	HOME,
	isolateLaunch,
	quietly,
	restoreDeps,
	SCRATCH,
	utils,
} from "./launch-host.js";

afterEach(() => restoreDeps());
afterAll(() => fs.rmSync(SCRATCH, { recursive: true, force: true }));

const RAISE = "mozilla.widget.raise-on-setfocus";

async function launch(
	hostOs: "lin" | "mac" | "win",
	opts: Record<string, any>,
): Promise<Record<string, any>> {
	isolateLaunch();
	utils.utilsDeps.hostOsKey = () => hostOs;
	return quietly(() =>
		utils.launchOptions({
			headless: false,
			env: { HOME },
			i_know_what_im_doing: true,
			...opts,
		}),
	);
}

describe("a headed launch on macOS", () => {
	it.each([
		{ os: "macos" as const },
		{ passthrough: true },
	])("does not take the focus: %o", async (identity) => {
		const options = await launch("mac", identity);
		expect(options.firefoxUserPrefs[RAISE]).toBe(false);
	});

	it("keeps the caller's pref", async () => {
		const options = await launch("mac", {
			os: "macos",
			firefox_user_prefs: { [RAISE]: true },
		});
		expect(options.firefoxUserPrefs[RAISE]).toBe(true);
	});

	it("passes ignoreDefaultArgs on, which keeps it in the background", async () => {
		const ignoreDefaultArgs = ["-foreground"];
		const options = await launch("mac", { os: "macos", ignoreDefaultArgs });
		expect(options.ignoreDefaultArgs).toEqual(ignoreDefaultArgs);
	});
});

it.each([
	["lin", false],
	["win", false],
	["mac", true],
] as const)("other launches keep the stock pref: %s, headless %s", async (hostOs, headless) => {
	const options = await launch(hostOs, { os: "windows", headless });
	expect(options.firefoxUserPrefs).not.toHaveProperty(RAISE);
});
