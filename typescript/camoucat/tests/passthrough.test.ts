/**
 * passthrough: true: the browser presents this machine, so nothing is drawn or
 * injected, and the behaviour options still apply. Twin of
 * python/camoucat/tests/test_passthrough.py.
 */
import * as fs from "node:fs";
import { afterAll, afterEach, beforeEach, describe, expect, it } from "vitest";
import { IDENTITY_OPTIONS } from "../../core/src/passthrough.js";
import { ValueError } from "../src/exceptions.js";
import {
	BUNDLE_EXE,
	configOf,
	HOME,
	quietly,
	restoreDeps,
	SCRATCH,
	stubHost,
	utils,
	warnings,
} from "./launch-host.js";

const { NewContext } = await import("../src/sync_api.js");
const camoucat = await import("../src/index.js");

const PROXY = { server: "http://proxy.example.com:8080" };
const base = (opts: Record<string, any> = {}) => ({
	headless: true,
	executable_path: BUNDLE_EXE,
	exclude_addons: ["UBO" as const],
	env: { HOME },
	passthrough: true,
	...opts,
});

beforeEach(() => stubHost());
afterEach(() => restoreDeps());
afterAll(() => fs.rmSync(SCRATCH, { recursive: true, force: true }));

describe("passthrough", () => {
	it("sends the browser no identity", async () => {
		const options = await quietly(() =>
			utils.launchOptions(base({ i_know_what_im_doing: true })),
		);
		expect(configOf(options)).toEqual({});
		expect(options.env).not.toHaveProperty("FONTCONFIG_FILE");
		expect(options.firefoxUserPrefs).toEqual({});
	});

	it("keeps the behaviour options", async () => {
		const options = await quietly(() =>
			utils.launchOptions(
				base({
					block_images: true,
					main_world_eval: true,
					i_know_what_im_doing: true,
					proxy: PROXY,
				}),
			),
		);
		expect(configOf(options)).toEqual({ allowMainWorld: true });
		expect(options.firefoxUserPrefs["permissions.default.image"]).toBe(2);
		expect(options.proxy.server).toBe(PROXY.server);
	});

	it("warns that a proxy shows the machine through", async () => {
		const { warnings: caught } = await warnings.recordWarnings(() =>
			utils.launchOptions(base({ proxy: PROXY })),
		);
		expect(caught.map((w) => w.message).join("\n")).toMatch(/passthrough/);
	});

	it.each([
		["os", "windows"],
		["locale", "en-US"],
		["geoip", true],
		["window", [1280, 800]],
		["config", { "navigator.platform": "Win32" }],
		["ff_version", 140],
		["canvas_noise", true],
		["display_profile", "/x.icc"],
		["camera", true],
		["fingerprint", { navigator: { platform: "Win32" } }],
		["fingerprint_preset", true],
		["webgl_config", ["Intel", "Intel(R) HD Graphics"]],
		["cpu", "intel"],
		["screen", { maxWidth: 1920 }],
		["fonts", ["Arial"]],
		["custom_fonts_only", true],
		["pin_cpu_cores", true],
		["farm_gpu", true],
	])("throws for %s alongside it", async (option, value) => {
		await expect(
			utils.launchOptions(base({ [option]: value })),
		).rejects.toThrow(ValueError);
		await expect(
			utils.launchOptions(base({ [option]: value })),
		).rejects.toThrow(/passthrough/);
	});

	it("checks every identity option Camoucat takes", () => {
		// chrome_version is another launcher's; allow_os_mismatch Camoucat does not take.
		expect(
			IDENTITY_OPTIONS.filter(
				(name) => !["allow_os_mismatch", "chrome_version"].includes(name),
			).sort(),
		).toEqual(
			[
				"config",
				"os",
				"fingerprint",
				"fingerprint_preset",
				"webgl_config",
				"cpu",
				"screen",
				"window",
				"fonts",
				"custom_fonts_only",
				"locale",
				"geoip",
				"canvas_noise",
				"pin_cpu_cores",
				"ff_version",
			].sort(),
		);
	});

	it("gives its contexts no identity", async () => {
		const calls: any[] = [];
		const browser: any = {
			_camoucatPassthrough: true,
			async newContext(options: any) {
				calls.push(options);
				return {};
			},
		};
		await NewContext(browser, { proxy: PROXY, locale: "fr-FR" });
		expect(calls).toEqual([{ locale: "fr-FR", proxy: PROXY }]);
		await expect(NewContext(browser, { os: "windows" })).rejects.toThrow(
			/pass no os\./,
		);
	});

	it("is declared to the MCP server", () => {
		expect(camoucat.PASSTHROUGH).toBe(true);
	});
});

describe("passthrough with options the caller built", () => {
	it("leaves their contexts to them", async () => {
		const { NewBrowser } = await import("../src/sync_api.js");
		const browser: any = {
			on() {},
			version: () => "159.0",
			async newContext() {
				return {};
			},
		};
		const launched: any = await NewBrowser(
			{ launch: async () => browser } as any,
			{
				passthrough: true,
				from_options: { executablePath: BUNDLE_EXE, env: {} },
			},
		);
		expect(launched._camoucatPassthrough).toBe(false);
	});
});
