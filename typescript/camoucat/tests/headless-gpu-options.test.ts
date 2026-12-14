/**
 * A caller that launches with launchOptions() itself (Playwright's launch(), a Pro lease, camoufox-parity) got no
 * GPU for a headless launch on Linux: only NewBrowser picked one, and the browser drew in software.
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

async function envOf(
	env: Record<string, string>,
): Promise<Record<string, any>> {
	isolateLaunch();
	utils.utilsDeps.hostOsKey = () => "lin";
	utils.utilsDeps.headlessRenderNode = () => "/dev/dri/renderD129";
	const options = (await quietly(() =>
		utils.launchOptions({
			env: { HOME, ...env },
			headless: true,
			i_know_what_im_doing: true,
		}),
	)) as Record<string, any>;
	return options.env;
}

describe("launchOptions names the GPU a headless launch draws on", () => {
	it("picks one with no display", async () => {
		expect((await envOf({}))[utils.HEADLESS_RENDER_NODE_ENV]).toBe(
			"/dev/dri/renderD129",
		);
	});
	it("does not draw through the desktop's display", async () => {
		const env = await envOf({ DISPLAY: ":0" });
		expect(env[utils.HEADLESS_RENDER_NODE_ENV]).toBe("/dev/dri/renderD129");
		expect(env.DISPLAY).toBeUndefined();
	});
	it("keeps the node gpu= already named", async () => {
		const env = await envOf({
			[utils.HEADLESS_RENDER_NODE_ENV]: "/dev/dri/renderD130",
		});
		expect(env[utils.HEADLESS_RENDER_NODE_ENV]).toBe("/dev/dri/renderD130");
	});
});
