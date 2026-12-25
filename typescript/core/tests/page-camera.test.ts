/**
 * A page's camera (page_camera.ts): what a browser reading the video gets. How
 * each launcher's browser is told of it is in that launcher's tests. The twin of
 * test_page_camera.py.
 */
import { execFileSync, spawnSync } from "node:child_process";
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as net from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Access, PageCamera } from "../src/page_camera.js";
import { FIREFOX, Product } from "../src/product.js";

const PRODUCT = new Product("camoutest", "Camoutest", FIREFOX);
const hasFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0;

let dir: string;
let page: any;

/** Records what it would tell the browser. */
class Camera extends PageCamera {
	protected readonly product = PRODUCT;
	protected async send(access: Access, video = ""): Promise<void> {
		(this.page as any).settings.push({ access, video });
	}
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
	page = new EventEmitter();
	page.settings = [];
	page.camera = new Camera(page);
});

afterEach(() => {
	page.emit("close");
	fs.rmSync(dir, { recursive: true, force: true });
	vi.unstubAllEnvs();
	vi.restoreAllMocks();
});

describe.skipIf(!hasFfmpeg)("PageCamera", () => {
	it("plays a video once and says so", async () => {
		const red = clip("a:clip.mp4", "red");
		await page.camera.play(red);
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
		await page.camera.allow();
		expect(page.settings.at(-1).video).toBe("");
		await page.camera.play(red);
		expect(["", video]).not.toContain(page.settings.at(-1).video);
	});

	it("replaces a playing video in place", async () => {
		await page.camera.play(clip("red.mp4", "red"), { loop: true });
		const address = page.settings[0].video;
		const first = read(address);
		await new Promise((r) => setTimeout(r, 500));
		await page.camera.play(clip("blue.mp4", "blue"));
		expect(page.settings.at(-1).video).toBe(address);
		// Closed with no END: the browser connects again.
		expect((await first).subarray(-4).toString()).not.toBe("END\n");
		const got = await read(address);
		const frame = got.indexOf("\n") + 1 + 6;
		expect(Math.abs(got[frame + 64 * 36] - 240)).toBeLessThanOrEqual(3);
		expect(got.subarray(-4).toString()).toBe("END\n");
	});

	it("repeats a looped file, and goes when the page closes", async () => {
		await page.camera.play(clip("red.mp4", "red"), { loop: true });
		const address = page.settings[0].video;
		const got = await read(address, 100 * FRAME);
		expect(got.length).toBeGreaterThanOrEqual(100 * FRAME);
		page.emit("close");
		expect(fs.existsSync(path.dirname(address))).toBe(false);
	});

	it("reports a failing stream once, and does not end the video", async () => {
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		await page.camera.play("udp://nowhere.invalid:1");
		for (let i = 0; i < 2; i++)
			expect((await read(page.settings[0].video)).length).toBe(0);
		expect(warn).toHaveBeenCalledTimes(1);
	});

	it("refuses what cannot be played before the browser hears of it", async () => {
		const text = path.join(dir, "text.mp4");
		fs.writeFileSync(text, "no video");
		await expect(page.camera.play(path.join(dir, "none"))).rejects.toThrow(
			/is not a file/,
		);
		await expect(page.camera.play(3 as any)).rejects.toThrow(TypeError);
		await expect(page.camera.play(text)).rejects.toThrow(/cannot play/);
		vi.stubEnv(PRODUCT.envVar("FFMPEG"), "/none/ffmpeg");
		await expect(page.camera.play("udp://127.0.0.1:1")).rejects.toThrow(
			PRODUCT.envVar("FFMPEG"),
		);
		expect(page.settings).toEqual([]);
	});
});
