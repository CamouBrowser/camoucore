/**
 * camera(page) on a real Camoucat Pro build: ffmpeg's video in a page's
 * getUserMedia, end to end. The twin of test_page_camera_browser.py.
 *
 * Opt-in, as e2e.test.ts is; the build needs a lease or a Pro key:
 *
 *   CAMOUCAT_E2E=1 CAMOUCAT_EXECUTABLE=/path/to/camoucat-bin \
 *     pnpm test camoucat/tests/page-camera-browser.test.ts
 */
import { execFileSync, spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as http from "node:http";
import type { AddressInfo } from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { Camoucat, camera } from "../src/index.js";

const EXECUTABLE = process.env.CAMOUCAT_EXECUTABLE ?? "";
const CAM_JS = fs.readFileSync(
	path.join(
		path.dirname(fileURLToPath(import.meta.url)),
		"../../../python/camoucat/tests/data/camera_page.js",
	),
	"utf-8",
);
const RED = [255, 0, 0];
const BLUE = [0, 0, 255];

function hasCamera(): boolean {
	const file = path.join(path.dirname(EXECUTABLE), "launch.json");
	if (!EXECUTABLE || !fs.existsSync(file)) return false;
	const { features = [] } = JSON.parse(fs.readFileSync(file, "utf-8"));
	return features.includes("camera");
}
const ENABLED =
	process.env.CAMOUCAT_E2E === "1" &&
	hasCamera() &&
	spawnSync("ffmpeg", ["-version"]).status === 0;

const feeds = () =>
	fs.readdirSync(os.tmpdir()).filter((f) => f.startsWith("camoucat-camera-"));

describe.skipIf(!ENABLED).each(["linux", "windows"] as const)(
	"camera(page) as %s",
	(identity) => {
		let dir: string;
		let server: http.Server;
		let url: string;
		let browser: any;
		let page: any;
		const clip = (name: string) => path.join(dir, name);

		async function until(condition: () => Promise<boolean> | boolean) {
			const deadline = Date.now() + 10_000;
			while (!(await condition())) {
				if (Date.now() > deadline) throw new Error("timed out");
				await new Promise((resolve) => setTimeout(resolve, 50));
			}
		}
		const ended = () => until(() => page.evaluate("cam.ended"));
		/** Read off the screen: an identity may not let a page read a canvas back. */
		const shows = async (want: number[]) => {
			const input = await page.screenshot({
				clip: { x: 100, y: 100, width: 8, height: 8 },
			});
			const pixel = execFileSync(
				"ffmpeg",
				[
					...["-v", "error", "-i", "-", "-frames:v", "1"],
					...["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
				],
				{ input },
			);
			return want.every((c, i) => Math.abs(c - pixel[i]) <= 8);
		};

		beforeAll(async () => {
			dir = fs.mkdtempSync(path.join(os.tmpdir(), "page-camera-browser-"));
			for (const [name, color, seconds] of [
				["red.mp4", "red", 3],
				["blue.mp4", "blue", 3],
				["short.mp4", "red", 1],
			] as const) {
				const source = `color=${color}:s=1280x720:r=30:d=${seconds}`;
				execFileSync("ffmpeg", [
					...["-v", "error", "-f", "lavfi", "-i", source],
					...["-pix_fmt", "yuv420p", "-movflags", "faststart", clip(name)],
				]);
			}
			server = http.createServer((request, response) => {
				if (request.url === "/red.mp4") {
					response.setHeader("content-type", "video/mp4");
					fs.createReadStream(clip("red.mp4")).pipe(response);
					return;
				}
				response.setHeader("content-type", "text/html");
				response.end("<!doctype html><title>camera</title><body>");
			});
			await new Promise<void>((resolve) =>
				server.listen(0, "127.0.0.1", resolve),
			);
			url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
			browser = await Camoucat({
				executable_path: EXECUTABLE,
				os: identity,
				camera: true,
				headless: true,
			});
		}, 60_000);

		afterEach(async () => {
			await page?.close();
		});

		afterAll(async () => {
			await browser?.close();
			server?.close();
			fs.rmSync(dir, { recursive: true, force: true });
		});

		async function open() {
			page = await browser.newPage();
			await page.goto(url);
			await page.evaluate(CAM_JS);
		}

		it("plays a video once and goes back to the prompt", async () => {
			await open();
			expect(await page.evaluate("cam.ask()")).toBe("asks");
			await camera(page).play(clip("red.mp4"));
			await page.evaluate("cam.open()");
			await page.waitForTimeout(1500);
			const got = await page.evaluate("cam.sample()");
			expect(got).toMatchObject({ size: [1280, 720], state: "live" });
			expect(Math.abs(got.fps - 30)).toBeLessThanOrEqual(2);
			expect(await shows(RED)).toBe(true);
			await ended();
			expect(await page.evaluate("cam.ask()")).toBe("asks");
		}, 30_000);

		it("loops a file without a pause until stop()", async () => {
			await open();
			await camera(page).play(clip("short.mp4"), { loop: true });
			await page.evaluate("cam.open()");
			await page.waitForTimeout(5000);
			const got = await page.evaluate("cam.sample()");
			expect(got.state).toBe("live");
			expect(Math.abs(got.fps - 30)).toBeLessThanOrEqual(2);
			expect(got.pause).toBeLessThan(0.5);
			await camera(page).stop();
			await ended();
			expect(await page.evaluate("cam.ask()")).toBe("asks");
		}, 30_000);

		it("replaces the video on screen", async () => {
			await open();
			await camera(page).play(clip("red.mp4"), { loop: true });
			await page.evaluate("cam.open()");
			await until(() => shows(RED));
			await camera(page).play(clip("blue.mp4"), { loop: true });
			await until(() => shows(BLUE));
			expect(await page.evaluate("cam.track.readyState")).toBe("live");
		}, 30_000);

		it("blocks and allows at will", async () => {
			await open();
			await camera(page).play(clip("red.mp4"), { loop: true });
			await page.evaluate("cam.open()");
			await camera(page).block();
			await ended();
			expect(await page.evaluate("cam.ask()")).toBe("NotAllowedError");
			await camera(page).allow();
			expect(await page.evaluate("cam.ask()")).toBe("given");
			await camera(page).stop();
			expect(await page.evaluate("cam.ask()")).toBe("asks");
		}, 30_000);

		it("plays a video from a URL", async () => {
			await open();
			await camera(page).play(`${url}red.mp4`);
			await page.evaluate("cam.open()");
			await until(() => shows(RED));
			await ended();
		}, 30_000);

		it("leaves nothing when the page closes", async () => {
			const before = feeds();
			await open();
			await camera(page).play(clip("red.mp4"), { loop: true });
			expect(feeds().length).toBe(before.length + 1);
			await page.evaluate("cam.open()");
			await page.close();
			await until(() => feeds().length <= before.length);
		}, 30_000);
	},
);
