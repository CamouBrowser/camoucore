/**
 * A page's camera (page_camera.ts): what it tells the browser, and what a
 * browser reading the video gets. The twin of test_page_camera.py.
 */
import { execFileSync, spawnSync } from "node:child_process";
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as net from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { drawMediaDevices } from "../src/fingerprints.js";
import { camera, mark } from "../src/page_camera.js";

const CONFIG = { "mediaDevices:enabled": true, "mediaDevices:webcams": 1 };
const hasFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0;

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

function clip(name: string, color: string): string {
	const file = path.join(dir, name);
	const source = `color=${color}:s=320x240:r=10:d=1`;
	execFileSync("ffmpeg", [
		...["-v", "error", "-f", "lavfi", "-i", source, `file:${file}`],
	]);
	return file;
}

/** The browser with the camera on, until the feed closes or `limit` bytes came. */
function read(address: string, limit = Number.POSITIVE_INFINITY) {
	return new Promise<Buffer>((resolve, reject) => {
		const chunks: Buffer[] = [];
		let size = 0;
		const socket = net.connect(address, () => socket.write("64x36@30\n"));
		socket.on("data", (chunk) => {
			chunks.push(chunk);
			size += chunk.length;
			if (size >= limit) socket.destroy();
		});
		socket.on("error", reject);
		socket.on("close", () => resolve(Buffer.concat(chunks)));
	});
}

const FRAME = 6 + (64 * 36 * 3) / 2;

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
	vi.unstubAllEnvs();
	vi.restoreAllMocks();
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

describe.skipIf(!hasFfmpeg)("camera(page).play", () => {
	it("plays a video once and says so", async () => {
		const red = clip("a:clip.mp4", "red");
		await camera(page).play(red);
		const { access, video } = page.settings[0];
		expect(access).toBe("allow");
		const got = await read(video);
		const header = got.indexOf("\n") + 1;
		expect(got.subarray(0, header).toString()).toMatch(
			/^YUV4MPEG2 W64 H36 F30:1/,
		);
		expect(got.subarray(-4).toString()).toBe("END\n");
		// One second of 10 fps, at the 30 the camera asked for.
		const frames = (got.length - header - 4) / FRAME;
		expect(Number.isInteger(frames)).toBe(true);
		expect(Math.abs(frames - 30)).toBeLessThanOrEqual(2);
		// BT.601 red
		const frame = header + 5 * FRAME + 6;
		expect(Math.abs(got[frame] - 81)).toBeLessThanOrEqual(3);
		expect(Math.abs(got[frame + 64 * 36] - 90)).toBeLessThanOrEqual(3);

		// What it was given is over: allow() does not bring it back, play() does.
		await camera(page).allow();
		expect(page.settings.at(-1).video).toBe("");
		await camera(page).play(red);
		expect(["", video]).not.toContain(page.settings.at(-1).video);
	});

	it("replaces a playing video in place", async () => {
		await camera(page).play(clip("red.mp4", "red"), { loop: true });
		const address = page.settings[0].video;
		const first = read(address);
		await new Promise((r) => setTimeout(r, 500));
		await camera(page).play(clip("blue.mp4", "blue"));
		expect(page.settings.at(-1).video).toBe(address);
		// Closed with no END: the browser connects again.
		expect((await first).subarray(-4).toString()).not.toBe("END\n");
		const got = await read(address);
		const frame = got.indexOf("\n") + 1 + 6;
		expect(Math.abs(got[frame + 64 * 36] - 240)).toBeLessThanOrEqual(3);
		expect(got.subarray(-4).toString()).toBe("END\n");
	});

	it("repeats a looped file, and goes when the page closes", async () => {
		await camera(page).play(clip("red.mp4", "red"), { loop: true });
		const address = page.settings[0].video;
		const got = await read(address, 100 * FRAME);
		expect(got.length).toBeGreaterThanOrEqual(100 * FRAME);
		page.emit("close");
		expect(fs.existsSync(path.dirname(address))).toBe(false);
	});

	it("reports a failing stream once, and does not end the video", async () => {
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		await camera(page).play("udp://nowhere.invalid:1");
		for (let i = 0; i < 2; i++)
			expect((await read(page.settings[0].video)).length).toBe(0);
		expect(warn).toHaveBeenCalledTimes(1);
	});

	it("refuses what cannot be played before the browser hears of it", async () => {
		const text = path.join(dir, "text.mp4");
		fs.writeFileSync(text, "no video");
		await expect(camera(page).play(path.join(dir, "none"))).rejects.toThrow(
			/is not a file/,
		);
		await expect(camera(page).play(3 as any)).rejects.toThrow(TypeError);
		await expect(camera(page).play(text)).rejects.toThrow(/cannot play/);
		vi.stubEnv("CAMOUCAT_FFMPEG", "/none/ffmpeg");
		await expect(camera(page).play("udp://127.0.0.1:1")).rejects.toThrow(
			/CAMOUCAT_FFMPEG/,
		);
		expect(page.settings).toEqual([]);
	});
});
