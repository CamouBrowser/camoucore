/**
 * The camera of a page (core/src/page_camera.ts) in a Camouwolf Pro browser,
 * which takes the setting as a DevTools command (Emulation.setCamera) and keeps
 * it for the tab. The TS twin of page_camera.py.
 */
import type { CDPSession, Page } from "playwright-core";

import { type Access, PageCamera } from "../../core/src/page_camera.js";
import { ValueError } from "./exceptions.js";
import { PRODUCT } from "./product.js";

// What a page reads of a camera that plays a video: a common webcam, named as
// Chrome names a USB one on every OS.
export const DEVICE = {
	label: "HD Pro Webcam C920 (046d:082d)",
	width: 1920,
	height: 1080,
	frameRate: 30,
};

const cameras = new WeakMap<Page, Camera>();

/**
 * The camera of `page`, a Playwright page of a Camouwolf Pro browser.
 *
 *     await camera(page).play("clip.mp4");
 */
export function camera(page: Page): Camera {
	let found = cameras.get(page);
	if (!found) {
		found = new Camera(page);
		cameras.set(page, found);
	}
	return found;
}

/** One page's camera: see PageCamera. */
export class Camera extends PageCamera {
	protected readonly product = PRODUCT;
	#session: CDPSession | undefined;

	protected async send(access: Access, video = ""): Promise<void> {
		// A blocked page has the webcam too: it is refused one, not told there is none.
		const setting = {
			access,
			...((video || access === "block") && {
				video: { address: video, ...DEVICE },
			}),
		};
		try {
			this.#session ??= await this.page.context().newCDPSession(this.page);
			// Playwright's types know stock Chromium's commands only.
			await this.#session.send("Emulation.setCamera" as any, setting as any);
		} catch (error) {
			this.drop();
			if ((error as Error).message.includes("wasn't found"))
				throw new ValueError(
					"camera(page): it needs a Camouwolf Pro build whose cameras can play a video, and this browser has none.",
				);
			throw error;
		}
	}
}
