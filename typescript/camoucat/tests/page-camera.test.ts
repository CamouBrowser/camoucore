/**
 * A page's camera (page_camera.ts): what it tells the browser. The video
 * itself is core/tests/page-camera.test.ts. The twin of test_page_camera.py.
 */
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { drawMediaDevices } from "../src/fingerprints.js";
import { camera, mark } from "../src/page_camera.js";

const CONFIG = { "mediaDevices:enabled": true, "mediaDevices:webcams": 1 };

let dir: string;
let page: any;

function makePage(browser: object): any {
	const context = { browser: () => browser };
	const made: any = new EventEmitter();
	made.context = () => context;
	made.settings = [];
	made.addInitScript = async ({ content }: { content: string }) => {
		const setting = /^camoucatCamera: \((.*)\);$/.exec(content)?.[1];
		made.settings.push(JSON.parse(setting as string));
	};
	return made;
}

beforeEach(() => {
	dir = fs.mkdtempSync(path.join(os.tmpdir(), "page-camera-test-"));
	fs.writeFileSync(
		path.join(dir, "launch.json"),
		'{"features": ["camera"], "rules": []}',
	);
	const browser = {};
	mark(
		browser as any,
		{ executablePath: path.join(dir, "camoucat-bin") },
		CONFIG,
	);
	page = makePage(browser);
});

afterEach(() => {
	page.emit("close");
	fs.rmSync(dir, { recursive: true, force: true });
});

describe("camera(page)", () => {
	it("says why a page has no camera to control", () => {
		expect(() => camera(makePage({}))).toThrow(/not launched by Camoucat/);
		const executablePath = path.join(dir, "camoucat-bin");
		for (const [options, config, why] of [
			[{ executablePath: "/none/camoucat-bin" }, CONFIG, /Camoucat Pro build/],
			[{}, CONFIG, /Camoucat Pro build/],
			[
				{ executablePath },
				{ ...CONFIG, "mediaDevices:webcams": 0 },
				/camera: true/,
			],
		] as const) {
			const browser = {};
			mark(browser as any, options, config);
			expect(() => camera(makePage(browser))).toThrow(why);
		}
	});

	it("allows, blocks and stops, and says nothing before a call", async () => {
		expect(camera(page)).toBe(camera(page));
		expect(page.settings).toEqual([]);
		await camera(page).allow();
		await camera(page).block();
		await camera(page).stop();
		await camera(page).stop();
		expect(page.settings.map((s: any) => [s.access, s.video])).toEqual([
			["allow", ""],
			["block", ""],
			["ask", ""],
			["ask", ""],
		]);
		expect(new Set(page.settings.map((s: any) => s.id)).size).toBe(4);
	});

	it.each([
		"win",
		"mac",
		"lin",
	])("camera: true draws a %s machine that has one", (osKey) => {
		for (let seed = 0; seed < 200; seed++)
			expect(
				drawMediaDevices(osKey, seed, true)["mediaDevices:webcams"],
			).toBeGreaterThanOrEqual(1);
	});
});
