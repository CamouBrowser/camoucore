/**
 * humanize through this launcher: NewBrowser attaches the engines to what it
 * launched and checks the setting first, and launchServer refuses them. The
 * engines are camoucore's (core/tests/humanize-playwright.test.ts), run here
 * on the same fake browser (core/tests/humanize-page.ts).
 */
import { describe, expect, it, vi } from "vitest";
import { fakeBrowser, recording } from "../../core/tests/humanize-page.js";
import { myuri, raw } from "../src/humanize.js";
import { launchServer } from "../src/server.js";
import { NewBrowser } from "../src/sync_api.js";

describe("humanize", () => {
	it("NewBrowser attaches the parts to what it launched", async () => {
		const browser = fakeBrowser();
		const launch = vi.fn(async () => browser);
		const { seen, mouse } = recording();
		const launched: any = await NewBrowser({ launch } as any, {
			from_options: { headless: true },
			humanize: { mouse, keyboard: raw(), scroll: raw() },
		});
		await (await launched.newPage()).mouse.move(1, 2);
		expect(seen).toEqual([[1, 2]]);
	});

	it("NewBrowser checks the setting before it launches", async () => {
		const launch = vi.fn();
		await expect(
			NewBrowser({ launch } as any, {
				from_options: { headless: true },
				humanize: { mouse: { engine: "myuri", options: { move: 1 } } },
			}),
		).rejects.toThrow("takes the function that replaces the part");
		expect(launch).not.toHaveBeenCalled();
	});

	it("launchServer refuses humanize", async () => {
		await expect(
			launchServer({ humanize: { mouse: myuri() } }),
		).rejects.toThrow("launch_server() cannot run humanize engines");
	});
});
