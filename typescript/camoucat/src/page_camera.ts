/**
 * The camera of a page (core/src/page_camera.ts) in a Camoucat Pro browser,
 * which (TargetRegistry.js) takes the setting out of the page's init scripts
 * before any of them reach the page. The TS twin of page_camera.py.
 */
import * as fs from "node:fs";
import type { Browser, BrowserContext, Page } from "playwright-core";

import { type Access, PageCamera } from "../../core/src/page_camera.js";
import { ValueError } from "./exceptions.js";
import { buildFile } from "./pkgman.js";
import { PRODUCT } from "./product.js";

// What the build's launch.json names under "features".
const FEATURE = "camera";

// What a launcher launched, and why its pages have no camera to control: ""
// when they have one.
const launched = new WeakMap<object, string>();
const cameras = new WeakMap<Page, Camera>();
let ids = 0;

/** Note on a launched browser or persistent context whether its pages have a
 * camera to control, and if not, why. */
export function mark(
	target: Browser | BrowserContext,
	fromOptions: Readonly<Record<string, any>>,
	config: Readonly<Record<string, any>>,
): void {
	const executable = fromOptions.executablePath ?? fromOptions.executable_path;
	let reason = "";
	if (!executable || !features(String(executable)).includes(FEATURE))
		reason =
			"it needs a Camoucat Pro build whose cameras can play a video, and this browser has none.";
	else if (!config["mediaDevices:enabled"] || !config["mediaDevices:webcams"])
		reason =
			"this identity has no camera. Launch with camera: true to draw one that has.";
	launched.set(target, reason);
}

function features(executable: string): string[] {
	const file = buildFile(executable, "launch.json");
	if (!fs.existsSync(file)) return [];
	return JSON.parse(fs.readFileSync(file, "utf-8")).features ?? [];
}

/**
 * The camera of `page`, a Playwright page of a browser Camoucat Pro launched.
 *
 *     await camera(page).play("clip.mp4");
 */
export function camera(page: Page): Camera {
	let found = cameras.get(page);
	if (!found) {
		const context = page.context();
		const browser = context.browser();
		const reason =
			launched.get(context) ??
			(browser ? launched.get(browser) : undefined) ??
			"its browser was not launched by Camoucat.";
		if (reason) throw new ValueError(`camera(page): ${reason}`);
		found = new Camera(page);
		cameras.set(page, found);
	}
	return found;
}

/** One page's camera: see PageCamera. */
export class Camera extends PageCamera {
	protected readonly product = PRODUCT;

	protected async send(access: Access, video = ""): Promise<void> {
		// The id makes a repeated setting a new one: the browser may have ended the last.
		const setting = JSON.stringify({ access, video, id: ++ids });
		await this.page.addInitScript({
			content: `camoucatCamera: (${setting});`,
		});
	}
}
