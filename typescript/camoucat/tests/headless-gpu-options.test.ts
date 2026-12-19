/**
 * A caller that launches with launchOptions() itself (Playwright's launch(), a Pro lease, camoufox-parity) got no
 * GPU for a headless launch on Linux: only NewBrowser picked one, and the browser drew in software. So did any
 * headless launch from a desktop, whose display kept the browser off the GPU.
 */

import * as fs from "node:fs";
import * as path from "node:path";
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

const NODE = utils.HEADLESS_RENDER_NODE_ENV;
const BOOT = "/dev/dri/renderD129";
const X11 = { DISPLAY: ":0" };
const WAYLAND = { WAYLAND_DISPLAY: "wayland-0" };

/** What launchOptions leaves of the GPU's name and the display, on a build that draws headless on a GPU or not. */
async function launched(
	drawsOnGpu: boolean,
	gpu: string | null,
	env: Record<string, string>,
): Promise<Record<string, string>> {
	isolateLaunch();
	const build = fs.mkdtempSync(path.join(SCRATCH, "build-"));
	fs.writeFileSync(
		path.join(build, "camoucat.cfg"),
		drawsOnGpu
			? 'defaultPref("layers.gpu-process.allow-headless", true);\n'
			: "// older build\n",
	);
	utils.utilsDeps.launchPath = (() => path.join(build, "camoucat-bin")) as any;
	utils.utilsDeps.hostOsKey = () => "lin";
	utils.utilsDeps.headlessRenderNode = () => gpu;
	const options = (await quietly(() =>
		utils.launchOptions({
			env: { HOME, ...env },
			headless: true,
			i_know_what_im_doing: true,
		}),
	)) as Record<string, any>;
	return Object.fromEntries(
		Object.entries(options.env as Record<string, string>).filter(([key]) =>
			[NODE, "DISPLAY", "WAYLAND_DISPLAY"].includes(key),
		),
	);
}

describe("launchOptions names the GPU a headless launch draws on", () => {
	it.each([
		[{}, { [NODE]: BOOT }],
		[{ ...X11, ...WAYLAND }, { [NODE]: BOOT }],
		[
			{ ...X11, [NODE]: "/dev/dri/renderD130" },
			{ [NODE]: "/dev/dri/renderD130" },
		],
		[{ ...X11, [NODE]: "" }, { [NODE]: "" }],
	])("with or without a display (%o)", async (env, expected) => {
		expect(await launched(true, BOOT, env as any)).toEqual(expected);
	});

	// A server or VM with no GPU draws in software, on Xvfb or with no display.
	it.each([{}, X11])("names none on a host with no GPU (%o)", async (env) => {
		expect(await launched(true, null, env as any)).toEqual(env);
	});

	// It would draw on the display's card and say nothing.
	it("an older build on a display refuses a named GPU", async () => {
		await expect(
			launched(false, BOOT, { ...X11, [NODE]: BOOT }),
		).rejects.toThrow(/not on a GPU you name/);
	});

	// An older build ignores the name, and its WebGL is the display's.
	it.each([
		X11,
		WAYLAND,
	])("leaves an older build its display (%o)", async (env) => {
		expect(await launched(false, BOOT, env as any)).toEqual(env);
	});
});
