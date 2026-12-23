/**
 * A page's camera (page_camera.ts): the command the browser is given. The video
 * itself is core/tests/page-camera.test.ts. The twin of test_page_camera.py.
 */
import { execFileSync, spawnSync } from "node:child_process";
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, describe, expect, it } from "vitest";

import { camera, DEVICE } from "../src/page_camera.js";

const hasFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0;
let page: any;

/** A Playwright page, its context and its CDP session. */
function makePage(error?: string): any {
	const made: any = new EventEmitter();
	made.sent = [];
	made.sessions = 0;
	made.context = () => made;
	made.newCDPSession = async () => {
		made.sessions++;
		return made;
	};
	made.send = async (method: string, params: unknown) => {
		if (error) throw new Error(error);
		made.sent.push([method, params]);
	};
	return made;
}

afterEach(() => page?.emit("close"));

describe("camera(page)", () => {
	it.skipIf(!hasFfmpeg)(
		"tells the browser once per call, on one session",
		async () => {
			const dir = fs.mkdtempSync(path.join(os.tmpdir(), "page-camera-test-"));
			const clip = path.join(dir, "clip.mp4");
			execFileSync("ffmpeg", [
				...["-v", "error", "-f", "lavfi", "-i", "color=red:s=64x36:r=10:d=1"],
				clip,
			]);
			page = makePage();
			expect(camera(page)).toBe(camera(page));
			expect([page.sent, page.sessions]).toEqual([[], 0]);
			await camera(page).play(clip);
			await camera(page).allow();
			await camera(page).block();
			await camera(page).stop();
			fs.rmSync(dir, { recursive: true });
			const video = {
				address: page.sent[0][1].video.address,
				...DEVICE,
			};
			expect(page.sessions).toBe(1);
			expect(page.sent).toEqual([
				["Emulation.setCamera", { access: "allow", video }],
				["Emulation.setCamera", { access: "allow", video }],
				[
					"Emulation.setCamera",
					{ access: "block", video: { ...video, address: "" } },
				],
				["Emulation.setCamera", { access: "ask" }],
			]);
		},
	);

	it("says when the browser has no such command", async () => {
		page = makePage("'Emulation.setCamera' wasn't found");
		await expect(camera(page).allow()).rejects.toThrow(/Camouwolf Pro build/);
		page = makePage("Target closed");
		await expect(camera(page).allow()).rejects.toThrow("Target closed");
	});
});
