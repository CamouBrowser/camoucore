/**
 * myuri's smart actions on Playwright pages: core/src/launcher/_humanize_playwright.ts,
 * run with this launcher's humanize setting. The TypeScript twin of
 * python/camouwolf/src/_humanize_playwright.py.
 */

import { HUMANIZE } from "./humanize.js";

export {
	clock,
	FRAME_ORIGIN,
	VIEWPORT,
} from "../../core/src/launcher/_humanize_playwright.js";

/**
 * Run the engines of `humanize` on a Browser or BrowserContext: Camouwolf() and
 * NewBrowser() call this themselves; for one from `connect()`, launch it
 * without humanize and call this.
 */
export const { attach } = HUMANIZE;
