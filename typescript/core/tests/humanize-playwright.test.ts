/**
 * myuri on Playwright pages: the parts passed to myuri(), raw() channels and
 * the page wrappers. The twin of python/core/tests/test_humanize_playwright.py,
 * against the same fake page (humanize-page.ts) and the same recorded sequence,
 * python/core/tests/data/humanize-sequence.json.
 *
 * The engines are the same for every launcher; HUMANIZE is a test launcher's
 * binding, which only words the messages.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import {
	Actions,
	HIT_TEST_JS,
	makeRng,
	type PartContext,
} from "@jwriter20/myuri";
import { errors } from "playwright-core";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { clock } from "../src/launcher/_humanize_playwright.js";
import {
	CHANNELS,
	Humanizer,
	type MyuriOptions,
	myuri,
	raw,
} from "../src/launcher/humanize.js";
import * as warnings from "../src/warnings.js";
import {
	type Box,
	FRAME,
	fakeBrowser,
	LAYOUT,
	recording,
} from "./humanize-page.js";
import { PRODUCT } from "./launcher.js";

const HUMANIZE = new Humanizer(PRODUCT, () => ({
	humanize_remote:
		"humanize runs on a remote browser. Each event myuri plays is a round trip over the network.",
}));
const { attach, normalize, drivenChannels } = HUMANIZE;

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SEQUENCE = JSON.parse(
	fs.readFileSync(
		path.resolve(
			HERE,
			"..",
			"..",
			"..",
			"python",
			"core",
			"tests",
			"data",
			"humanize-sequence.json",
		),
		"utf-8",
	),
);
// myuri waits on the clock; here a wait only moves the clock on.
const real = { ...clock };
beforeEach(() => {
	let now = 0;
	clock.now = () => now;
	clock.sleep = async (ms) => {
		now += ms;
	};
});
afterEach(() => {
	Object.assign(clock, real);
});

const allRaw = () => Object.fromEntries(CHANNELS.map((c) => [c, raw()]));

/** A page whose channels are raw() except those `humanize` names. */
async function attachedPage(humanize: Record<string, unknown>, seed = 7) {
	const browser = fakeBrowser();
	attach(browser, { ...allRaw(), seed, ...humanize }, "linux");
	return { browser, page: (await browser.newPage()) as any };
}

const names = (browser: { events: unknown[][] }) =>
	browser.events.map((e) => e[0]);

const inBox = (x: number, y: number, box: Box) =>
	box.x <= x && x <= box.x + box.width && box.y <= y && y <= box.y + box.height;

const moves = (browser: { events: unknown[][] }) =>
	browser.events.filter((e) => e[0] === "mouse.move") as [
		string,
		number,
		number,
	][];

// ---- the shared scenario ---------------------------------------------------

/** Parts that draw from the stream and play, in place of myuri's timing
 * (which follows the clock). myuri still scrolls, aims and checks the hits. */
function scenarioParts() {
	const at = { x: 0, y: 0 };
	const parts: MyuriOptions = {
		move: (_page, x, y, { rng, play }) => {
			const n = 2 + Math.floor(rng() * 3);
			const { x: sx, y: sy } = at;
			Object.assign(at, { x, y });
			return play(
				Array.from({ length: n }, (_, i) => [
					"move",
					sx + ((x - sx) * (i + 1)) / n,
					sy + ((y - sy) * (i + 1)) / n,
					i + 1,
				]),
			);
		},
		press: (_page, button, _count, { rng, play }) =>
			play([
				["down", button, 0],
				["up", button, 1 + Math.floor(rng() * 3)],
			]),
		wheel: (_page, dx, dy, { rng, play }) => {
			const n = 2 + Math.floor(rng() * 2);
			return play(
				Array.from({ length: n }, (_, i) => ["wheel", dx / n, dy / n, i]),
			);
		},
		type: (_page, text, { rng, play }) => {
			const steps: any[] = [];
			let t = 0;
			for (const ch of text) {
				steps.push(["key", ch, "down", t]);
				t += 1 + Math.floor(rng() * 3);
				steps.push(["key", ch, "up", t]);
			}
			return play(steps);
		},
		// A Playwright call inside a part is Playwright's own.
		key: (page, key) => page.keyboard.press(key),
	};
	return {
		mouse: myuri({ move: parts.move, press: parts.press }),
		keyboard: myuri({ type: parts.type, key: parts.key }),
		scroll: myuri({ wheel: parts.wheel }),
	};
}

async function scenario() {
	const { browser, page } = await attachedPage(scenarioParts(), 1234);
	await page.mouse.move(300, 200);
	await page.mouse.wheel(0, 480);
	await page.locator("#far").click();
	await page.locator("#near").hover({ position: { x: 5, y: 6 } });
	await page.locator("#name").fill("Hi there");
	await page.keyboard.press("Enter");
	await page.keyboard.type("ok");
	await page.mouse.click(10, 20);
	await page.click("#near");
	await page.fill("#name", "");
	await page.locator("#near").click({ trial: true });
	return browser.events;
}

describe("the scenario", () => {
	it("matches the sequence the Python launcher recorded", async () => {
		expect(await scenario()).toEqual(SEQUENCE.events);
	});
});

// ---- myuri's own parts -----------------------------------------------------

describe("myuri", () => {
	it("moves to a point in the box and clicks there", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		await page.locator("#near").click();
		const last = moves(browser).at(-1) as [string, number, number];
		expect(moves(browser).length).toBeGreaterThan(1);
		expect(names(browser)).not.toContain("locator.click");
		expect(inBox(last[1], last[2], LAYOUT["#near"])).toBe(true);
		expect(browser.events.slice(-2)).toEqual([
			["mouse.down", "left", 1],
			["mouse.up", "left", 1],
		]);
	});

	it("reaches into an iframe at its offset", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		await page.locator("#framed").click();
		const [, x, y] = moves(browser).at(-1) as [string, number, number];
		const framed = LAYOUT["#framed"];
		expect(
			inBox(x, y, {
				...framed,
				x: framed.x + FRAME[0],
				y: framed.y + FRAME[1],
			}),
		).toBe(true);
	});

	it("names the frame elements around a locator, innermost first", async () => {
		const { page } = await attachedPage({ mouse: myuri() });
		const host = page[Symbol.for("camoucore.humanize-actions")].host;
		const child = page.frameOf["#framed"];
		page.frameOf["#framed"] = new page.FakeFrame(page, child, "grandchild");
		const frames = await host.frames(page.locator("#framed"));
		expect(frames.map((frame: any) => frame.name)).toEqual([
			"element of grandchild",
			"element of child",
		]);
		// The locator's own handle is let go of; a frame's element is asked for once.
		expect(page.handles).toEqual([
			["dispose", "handle of #framed"],
			["frameElement", "grandchild"],
			["frameElement", "child"],
		]);
		const again = await host.frames(page.locator("#framed"));
		expect(again.map((frame: any, i: number) => frame === frames[i])).toEqual([
			true,
			true,
		]);
		expect(
			page.handles.filter((h: unknown[]) => h[0] === "frameElement"),
		).toHaveLength(2);
		// myuri's page reads run on a frame's element as on a locator.
		const at = { x: 1, y: 2, pressing: false };
		expect(await host.evaluate(frames[0], HIT_TEST_JS, at)).toBeNull();
		expect(page.handles.at(-1)).toEqual([
			"evaluate",
			"element of grandchild",
			HIT_TEST_JS,
			at,
		]);
	});

	it("names no frame around a locator in the page's own window", async () => {
		const { page } = await attachedPage({ mouse: myuri() });
		const host = page[Symbol.for("camoucore.humanize-actions")].host;
		expect(await host.frames(page.locator("#near"))).toEqual([]);
		expect(page.handles).toEqual([]);
	});

	it("scrolls from script as Playwright does, where myuri asks the host to", async () => {
		// myuri's scroll channel wheels; what no wheel reaches, the host scrolls
		// as Playwright does.
		const { browser, page } = await attachedPage({
			mouse: myuri(),
			scroll: myuri(),
		});
		const host = page[Symbol.for("camoucore.humanize-actions")].host;
		await host.scrollIntoView(page.locator("#far"));
		expect(browser.events).toEqual([
			["locator.scrollIntoViewIfNeeded", "#far"],
		]);
	});

	it("wheels an element into view in mouse notches", async () => {
		const { browser, page } = await attachedPage({
			mouse: myuri(),
			scroll: myuri(),
		});
		await page.locator("#far").click();
		const wheels = browser.events.filter((e) => e[0] === "mouse.wheel");
		// A Linux or Windows mouse wheel scrolls in 100 px notches (docs/input-dispatch.md).
		expect(wheels.length).toBeGreaterThan(0);
		for (const [, dx, dy] of wheels as [string, number, number][]) {
			expect(dx).toBe(0);
			expect(dy !== 0 && dy % 100 === 0).toBe(true);
		}
		const [, x, y] = moves(browser).at(-1) as [string, number, number];
		const far = LAYOUT["#far"];
		expect(inBox(x, y, { ...far, y: far.y - page.scrollY })).toBe(true);
	});

	it("reaches for a covered point again", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		page.covered = ["<div> intercepts pointer events"];
		await page.locator("#near").click();
		expect(names(browser).filter((n) => n === "mouse.down")).toHaveLength(1);
		expect(page.covered).toEqual([]);
	});

	it("skips the check on a forced press", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		page.covered = ["<div> intercepts pointer events"];
		await page.locator("#near").click({ force: true });
		expect(names(browser).filter((n) => n === "mouse.down")).toHaveLength(1);
		expect(page.covered).toHaveLength(1);
	});

	it("raises as Playwright does for a point covered past the timeout", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		page.covered = Array(100).fill("<div> intercepts pointer events");
		const click = page.locator("#near").click({ timeout: 300 });
		await expect(click).rejects.toThrow(errors.TimeoutError);
		await expect(click).rejects.toThrow(
			/^Timeout 300ms exceeded: click <div> intercepts pointer events$/,
		);
		expect(names(browser)).not.toContain("mouse.down");
	});

	it("hovers with the move alone", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		await page.locator("#near").hover();
		expect(names(browser)).toContain("mouse.move");
		for (const name of ["mouse.down", "mouse.up", "locator.hover"])
			expect(names(browser)).not.toContain(name);
	});

	it("checks only when the state differs, and frames take the locator flow", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		await page.check("#near");
		await page.check("#near");
		await page.mainFrame().click("#near");
		expect(names(browser).filter((n) => n === "mouse.down")).toHaveLength(2);
		expect(page.checked.has("#near")).toBe(false);
	});

	it("makes the click before a fill", async () => {
		const { browser, page } = await attachedPage({ mouse: myuri() });
		await page.fill("#name", "text");
		expect(names(browser)).toContain("mouse.move");
		expect(names(browser).slice(-2)).toEqual(["mouse.up", "locator.fill"]);
	});

	it("types into the field it selected", async () => {
		const { browser, page } = await attachedPage({
			keyboard: myuri(),
			settings: { typing: { wpm: 200 } },
		});
		await page.fill("#name", "hi");
		const kinds = names(browser);
		// With a raw mouse the click before the fill is Playwright's.
		expect(kinds.indexOf("locator.click")).toBeLessThan(
			kinds.indexOf("locator.selectText"),
		);
		expect(kinds.indexOf("locator.selectText")).toBeLessThan(
			kinds.indexOf("keyboard.down"),
		);
		// What the field holds, with myuri's typos corrected as it corrects them.
		let field = "";
		for (const [kind, key] of browser.events as [string, string][])
			if (kind === "keyboard.down" || kind === "keyboard.insertText")
				field = key === "Backspace" ? field.slice(0, -1) : field + key;
		expect(field).toBe("hi");
	});

	it("follows the seed", async () => {
		const clicked = async (seed: number) => {
			const { browser, page } = await attachedPage({ mouse: myuri() }, seed);
			await page.locator("#near").click();
			return moves(browser);
		};
		expect(await clicked(1)).toEqual(await clicked(1));
		expect(await clicked(1)).not.toEqual(await clicked(2));
	});

	it("sets myuri's speed from the settings", async () => {
		const reports = async (settings: object) => {
			let total = 0;
			for (let seed = 0; seed < 10; seed++) {
				const { browser, page } = await attachedPage(
					{ mouse: myuri(), settings },
					seed,
				);
				await page.mouse.move(900, 600);
				total += names(browser).filter((n) => n === "mouse.move").length;
			}
			return total;
		};
		// The pointer reports about every 10 ms, so a faster move reports less often.
		expect(await reports({ mouse: { speedFactor: 3 } })).toBeLessThan(
			(await reports({})) / 2,
		);
	});
});

// ---- parts and raw() channels ----------------------------------------------

describe("parts", () => {
	it("get the page and can call myuri's through default", async () => {
		const seen: unknown[][] = [];
		const { browser, page } = await attachedPage({
			mouse: myuri({
				move: (p, x, y, { default: myuris }: PartContext<void>) => {
					seen.push([p, x, y]);
					return myuris();
				},
			}),
		});
		await page.mouse.move(50, 60);
		expect(seen).toEqual([[page, 50, 60]]);
		expect(moves(browser).at(-1)).toEqual(["mouse.move", 50, 60]);
	});

	it("reach Playwright when they call their own channel", async () => {
		const { browser, page } = await attachedPage({
			mouse: myuri({
				move: async (p, x, y) => {
					await p.mouse.move(x - 1, y - 1);
					return p.mouse.move(x, y);
				},
			}),
		});
		await page.mouse.move(50, 60);
		expect(browser.events).toEqual([
			["mouse.move", 49, 59],
			["mouse.move", 50, 60],
		]);
	});

	it("an intoView part is the scroll a click uses", async () => {
		const scrolled: string[] = [];
		const { browser, page } = await attachedPage({
			mouse: myuri(),
			scroll: myuri({
				intoView: (_p, locator) => {
					scrolled.push(locator.selector);
					return locator.scrollIntoViewIfNeeded();
				},
			}),
		});
		await page.locator("#far").click();
		expect(new Set(scrolled)).toEqual(new Set(["#far"]));
		expect(names(browser)).not.toContain("mouse.wheel");
		expect(names(browser).filter((n) => n === "mouse.down")).toHaveLength(1);
	});

	it("a raw scroll is Playwright's, and a raw mouse is one move", async () => {
		const mouse = await attachedPage({ mouse: myuri() });
		await mouse.page.locator("#far").click();
		expect(names(mouse.browser)).toContain("locator.scrollIntoViewIfNeeded");
		expect(names(mouse.browser)).not.toContain("mouse.wheel");

		const scroll = await attachedPage({ scroll: myuri() });
		await scroll.page.locator("#far").click();
		const kinds = names(scroll.browser);
		// myuri wheels over the scroller, reached in one move, then Playwright clicks.
		// A first long scroll takes two passes (myuri reads the page's px per wheel
		// px from the first), and the raw mouse sends each pass's move as asked.
		expect(kinds[0]).toBe("mouse.move");
		expect(
			new Set(moves(scroll.browser).map((e) => `${e[1]},${e[2]}`)).size,
		).toBe(1);
		expect(kinds.at(-1)).toBe("locator.click");
		expect(kinds).toContain("mouse.wheel");
	});

	it("propagate exceptions", async () => {
		const { page } = await attachedPage({
			keyboard: myuri({
				type: () => {
					throw new Error("part failed");
				},
			}),
		});
		await expect(page.keyboard.type("x")).rejects.toThrow("part failed");
	});
});

describe("attach", () => {
	it("wraps popups and new contexts, and leaves other browsers alone", async () => {
		const { seen, mouse } = recording();
		const { browser, page } = await attachedPage({ mouse });
		await page.context().openPage().mouse.move(1, 2);
		await (await browser.newContext()).openPage().mouse.move(3, 4);
		const other = await attachedPage({ keyboard: myuri() });
		await other.page.mouse.move(5, 6);
		expect(seen).toEqual([
			[1, 2],
			[3, 4],
		]);
		expect(other.browser.events).toEqual([["mouse.move", 5, 6]]);
		expect(() =>
			attach(browser, { ...allRaw(), mouse: myuri() }, "linux"),
		).toThrow("already attached");
	});

	it("attaches to a persistent context's existing pages", async () => {
		const { seen, mouse } = recording();
		const context = await fakeBrowser().newContext();
		const page = context.openPage();
		attach(context, { ...allRaw(), mouse }, "linux");
		await page.mouse.move(7, 8);
		expect(seen).toEqual([[7, 8]]);
	});

	it("warns on a remote connection, which a local one does not", async () => {
		const remote = async (isRemote: boolean) => {
			const browser = fakeBrowser();
			browser._connection = { isRemote: () => isRemote, dispatch: () => {} };
			const { warnings: caught } = await warnings.recordWarnings(async () =>
				attach(browser, { ...allRaw(), mouse: myuri() }, "linux"),
			);
			return caught.some((w) => w.message.includes("round trip"));
		};
		expect(await remote(true)).toBe(true);
		expect(await remote(false)).toBe(false);
	});

	it("an event during a call is not inside that call's part", async () => {
		// In process, the server answers inside the caller's async context.
		const { seen, mouse } = recording();
		const browser = fakeBrowser();
		let onEvent = () => {};
		browser._connection = { isRemote: () => false, dispatch: () => onEvent() };
		let first = true;
		const move = mouse.options.move as NonNullable<MyuriOptions["move"]>;
		attach(
			browser,
			{
				...allRaw(),
				mouse: myuri({
					move: (p, x, y, ctx) => {
						if (first) {
							first = false;
							browser._connection.dispatch();
						}
						return move(p, x, y, ctx);
					},
				}),
			},
			"linux",
		);
		const page: any = await browser.newPage();
		let inner: Promise<unknown> = Promise.resolve();
		onEvent = () => {
			inner = page.mouse.move(1, 2);
		};
		await page.mouse.move(3, 4);
		await inner;
		expect(seen).toEqual([
			[1, 2],
			[3, 4],
		]);
	});
});

// ---- the setting -----------------------------------------------------------

describe("the setting", () => {
	it("names the channels an engine drives", () => {
		expect(
			drivenChannels({ mouse: myuri(), keyboard: raw(), scroll: raw() }),
		).toEqual(["mouse"]);
		expect(drivenChannels({ mouse: raw() })).toEqual(["keyboard", "scroll"]);
		expect(drivenChannels(null)).toEqual([]);
	});

	it("refuses a channel set to null; an omitted one is myuri", () => {
		expect(() => normalize({ mouse: null })).toThrow(
			'humanize["mouse"]=None is not an engine',
		);
		expect(normalize({}).engines.mouse.engine).toBe("myuri");
		expect(normalize({ seed: null }).seed).toBeUndefined();
	});
});

// ---- the person a seed draws ---------------------------------------------------

const ACTIONS = Symbol.for("camoucore.humanize-actions");

async function actionsOf(
	humanize: Record<string, unknown>,
	seed = 7,
): Promise<Actions<any>> {
	const { page } = await attachedPage(humanize, seed);
	return page[ACTIONS];
}

describe("the person a seed draws", () => {
	it("is one person, around the settings", async () => {
		const wpm = async (seed: number) =>
			(await actionsOf({ keyboard: myuri() }, seed)).settings.typing.wpm;
		expect(await wpm(1)).toBe(await wpm(1));
		expect(await wpm(1)).not.toBe(await wpm(2));
		// Within settings.variation (0.2) of myuri's default, 80 wpm.
		for (let seed = 0; seed < 20; seed++) {
			expect(await wpm(seed)).toBeGreaterThanOrEqual(64);
			expect(await wpm(seed)).toBeLessThanOrEqual(96);
		}
	});

	it("takes a keyboard wpm as the typing setting", async () => {
		// myuri({ wpm }) on the keyboard, from before `settings`, is settings
		// typing.wpm: the same person, the same keys.
		const byPart = await actionsOf({ keyboard: myuri({ wpm: 200 }) });
		const bySetting = await actionsOf({
			keyboard: myuri(),
			settings: { typing: { wpm: 200 } },
		});
		expect(byPart.settings).toEqual(bySetting.settings);
		const typed = async (humanize: Record<string, unknown>) => {
			const { browser, page } = await attachedPage(humanize);
			await page.keyboard.type("hello");
			return browser.events;
		};
		expect(await typed({ keyboard: myuri({ wpm: 200 }) })).toEqual(
			await typed({ keyboard: myuri(), settings: { typing: { wpm: 200 } } }),
		);
	});

	it("plays the settings as given with no variation", async () => {
		// With settings.variation 0 the seed draws no traits: myuri runs on the
		// settings as given, pointing with a mouse, as a launcher did before the
		// seed drew a person (Actions with those settings and device "mouse").
		const actions = await actionsOf({
			keyboard: myuri({ wpm: 70 }),
			settings: { variation: 0 },
		});
		const before = new Actions(actions.host, makeRng(7), {
			os: "linux",
			settings: { typing: { wpm: 70 }, variation: 0 },
			device: "mouse",
		});
		expect(actions.device).toBe("mouse");
		expect(before.device).toBe("mouse");
		// Actions plays its device; settings.scroll.device is only its default.
		expect(actions.settings).toEqual({
			...before.settings,
			scroll: { ...before.settings.scroll, device: "mouse" },
		});
	});
});
