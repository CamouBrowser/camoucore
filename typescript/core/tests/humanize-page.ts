/**
 * A fake Playwright browser whose calls record what reaches Playwright, and
 * whose page answers myuri's page functions from a layout with a vertical
 * scroll: what core/tests/humanize-playwright.test.ts and a launcher's humanize
 * tests run myuri on. The Python twin is in
 * python/core/tests/test_humanize_playwright.py.
 */
import { HIT_TEST_JS, SCROLL_PLAN_JS } from "@jwriter20/myuri";
import { expect } from "vitest";
import {
	FRAME_ORIGIN,
	VIEWPORT,
} from "../src/launcher/_humanize_playwright.js";
import { FILL_NEEDS_CLICK } from "../src/launcher/driver_defaults.js";
import { myuri } from "../src/launcher/humanize.js";

export const SIZE = [1000, 700] as const;

// ---- the fake page ---------------------------------------------------------

export type Box = { x: number; y: number; width: number; height: number };

// Where the fake page lays out each selector, in document px. "#framed" is in
// an iframe whose viewport starts at (30, 40) in the page's.
export const LAYOUT: Record<string, Box> = {
	"#far": { x: 100, y: 1600, width: 80, height: 30 },
	"#name": { x: 40, y: 120, width: 200, height: 24 },
	"#near": { x: 500, y: 300, width: 50, height: 20 },
	"#framed": { x: 10, y: 10, width: 60, height: 20 },
};
export const FRAME = [30, 40] as const;

/** A browser whose calls record what reaches Playwright. Each has its own
 * Locator and Frame classes, like Playwright's, so patching one stays here. */
export function fakeBrowser() {
	const events: unknown[][] = [];
	const log = (...event: unknown[]) => {
		events.push(event);
	};

	class FakeLocator {
		constructor(
			readonly owner: FakePage,
			readonly selector: string,
		) {}
		page() {
			return this.owner;
		}
		first() {
			return new FakeLocator(this.owner, this.selector);
		}
		private log(name: string, ...args: unknown[]) {
			log(`locator.${name}`, this.selector, ...args);
		}
		/** The border box in its frame's viewport. */
		box(): Box {
			const box = { ...LAYOUT[this.selector] } as Box;
			if (this.selector !== "#framed") box.y -= this.owner.scrollY;
			return box;
		}
		async click(o: any = {}) {
			if (!o.trial) {
				this.owner.toggle(this.selector);
				this.owner.focused = this.selector;
			}
			this.log("click", o.position ?? null);
		}
		async dblclick(o: any = {}) {
			this.log("dblclick", o.position ?? null);
		}
		async hover(o: any = {}) {
			this.log("hover", o.position ?? null);
		}
		async check(o: any = {}) {
			this.log("check", o.position ?? null);
		}
		async uncheck(o: any = {}) {
			this.log("uncheck", o.position ?? null);
		}
		async fill(value: string) {
			this.log("fill", value);
		}
		async type(text: string) {
			this.log("type", text);
		}
		async pressSequentially(text: string) {
			this.log("pressSequentially", text);
		}
		async press(key: string) {
			this.log("press", key);
		}
		async scrollIntoViewIfNeeded() {
			const box = this.box();
			if (box.y < 0 || box.y + box.height > SIZE[1])
				this.owner.scrollY += box.y + box.height / 2 - SIZE[1] / 2;
			this.log("scrollIntoViewIfNeeded");
		}
		async selectText() {
			this.owner.focused = this.selector;
			this.log("selectText");
		}
		async focus() {
			this.owner.focused = this.selector;
			this.log("focus");
		}
		async isChecked() {
			return this.owner.checked.has(this.selector);
		}
		async elementHandle() {
			const page = this.owner;
			return new FakeHandle(
				page,
				`handle of ${this.selector}`,
				page.frameOf[this.selector] ?? page.mainFrame(),
			);
		}
		async boundingBox() {
			const box = this.box();
			if (this.selector === "#framed") {
				box.x += FRAME[0];
				box.y += FRAME[1];
			}
			return box;
		}
		async evaluate(fn: any, arg?: any) {
			const page = this.owner;
			if (String(fn) === FRAME_ORIGIN)
				return this.selector === "#framed"
					? [this.box().x, this.box().y]
					: null;
			if (fn === SCROLL_PLAN_JS) return this.plan(arg);
			if (fn === HIT_TEST_JS) {
				// What covers the point at each press, until the list runs out.
				page.aimed = this.selector;
				return page.covered.shift() ?? null;
			}
			if (String(fn) === FILL_NEEDS_CLICK)
				return page.focused !== this.selector;
			throw new Error(`unexpected page function ${String(fn).slice(0, 40)}`);
		}
		private plan(arg: any) {
			const box = this.box();
			const top = Math.max(box.y, 0);
			const bottom = Math.min(box.y + box.height, SIZE[1]);
			return {
				inView: box.y >= 0 && box.y + box.height <= SIZE[1],
				deltaY: box.y + box.height / 2 - SIZE[1] * arg.finishPosition,
				hoverX: SIZE[0] / 2,
				hoverY: SIZE[1] / 2,
				isPage: true,
				region: bottom <= top ? null : { ...box, y: top, height: bottom - top },
				box,
				borders: [2, 3],
			};
		}
	}

	/** Page and Frame methods that take a selector. */
	class SelectorMethods {
		protected call(_name: string, _selector: string, ..._args: unknown[]) {}
		async click(selector: string, _o?: any) {
			this.call("click", selector);
		}
		async dblclick(selector: string, _o?: any) {
			this.call("dblclick", selector);
		}
		async hover(selector: string, _o?: any) {
			this.call("hover", selector);
		}
		async check(selector: string, _o?: any) {
			this.call("check", selector);
		}
		async uncheck(selector: string, _o?: any) {
			this.call("uncheck", selector);
		}
		async fill(selector: string, value: string, _o?: any) {
			this.call("fill", selector, value);
		}
		async type(selector: string, text: string, _o?: any) {
			this.call("type", selector, text);
		}
		async press(selector: string, key: string, _o?: any) {
			this.call("press", selector, key);
		}
	}

	/** An ElementHandle: of a locator's element, or of a frame's. */
	class FakeHandle {
		constructor(
			readonly owner: FakePage,
			readonly name: string,
			readonly frame: FakeFrame | null = null,
		) {}
		async ownerFrame() {
			return this.frame;
		}
		async dispose() {
			this.owner.handles.push(["dispose", this.name]);
		}
		async evaluate(fn: any, arg?: any) {
			this.owner.handles.push(["evaluate", this.name, fn, arg]);
			if (fn === HIT_TEST_JS) return null;
			// Anything else asks a frame element where its window is and what
			// shows of it: all of it, at FRAME.
			const view = {
				x: FRAME[0],
				y: FRAME[1],
				width: SIZE[0] - FRAME[0],
				height: SIZE[1] - FRAME[1],
			};
			return { box: { ...view }, clip: { ...view }, scrolls: true };
		}
	}

	class FakeFrame extends SelectorMethods {
		constructor(
			readonly owner: FakePage,
			readonly parent: FakeFrame | null = null,
			readonly name = "main",
		) {
			super();
		}
		parentFrame() {
			return this.parent;
		}
		async frameElement() {
			this.owner.handles.push(["frameElement", this.name]);
			return new FakeHandle(this.owner, `element of ${this.name}`);
		}
		page() {
			return this.owner;
		}
		locator(selector: string) {
			return this.owner.locator(selector);
		}
		protected call(name: string, selector: string, ...args: unknown[]) {
			log(`page.frame.${name}`, selector, ...args);
		}
	}

	class FakePage extends SelectorMethods {
		covered: string[] = [];
		checked = new Set<string>();
		aimed: string | null = null;
		focused: string | null = null;
		scrollY = 0;
		timeout = 30000;
		// Playwright's client keeps the default timeout here.
		_timeoutSettings = { timeout: () => ({ timeout: this.timeout }) };
		private readonly frame = new FakeFrame(this);
		// The frame each selector's element is in, when not the main one, and
		// what was asked of frames and handles.
		readonly frameOf: Record<string, FakeFrame> = {
			"#framed": new FakeFrame(this, this.frame, "child"),
		};
		readonly handles: unknown[][] = [];
		readonly FakeFrame = FakeFrame;
		readonly mouse = {
			move: async (x: number, y: number) => log("mouse.move", x, y),
			down: async (o: any = {}) =>
				log("mouse.down", o.button ?? "left", o.clickCount ?? 1),
			up: async (o: any = {}) => {
				if (this.aimed) {
					this.toggle(this.aimed);
					this.focused = this.aimed;
				}
				log("mouse.up", o.button ?? "left", o.clickCount ?? 1);
			},
			wheel: async (dx: number, dy: number) => {
				this.scrollY += dy;
				log("mouse.wheel", dx, dy);
			},
			click: async (x: number, y: number) => log("mouse.click", x, y),
			dblclick: async (x: number, y: number) => log("mouse.dblclick", x, y),
		};
		readonly keyboard = {
			down: async (key: string) => log("keyboard.down", key),
			up: async (key: string) => log("keyboard.up", key),
			insertText: async (text: string) => log("keyboard.insertText", text),
			type: async (text: string) => log("keyboard.type", text),
			press: async (key: string) => log("keyboard.press", key),
		};
		constructor(readonly owner: FakeContext) {
			super();
		}
		context() {
			return this.owner;
		}
		mainFrame() {
			return this.frame;
		}
		locator(selector: string) {
			return new FakeLocator(this, selector);
		}
		toggle(selector: string) {
			if (!this.checked.delete(selector)) this.checked.add(selector);
		}
		async evaluate(fn: any) {
			expect(String(fn)).toBe(VIEWPORT);
			return [...SIZE];
		}
		protected call(name: string, selector: string, ...args: unknown[]) {
			log(`page.${name}`, selector, ...args);
		}
	}

	class FakeContext {
		readonly opened: FakePage[] = [];
		private handlers: ((page: FakePage) => void)[] = [];
		on(event: string, handler: (page: FakePage) => void) {
			expect(event).toBe("page");
			this.handlers.push(handler);
		}
		pages() {
			return this.opened;
		}
		/** A page the browser opened by itself, such as a popup. */
		openPage() {
			const page = new FakePage(this);
			this.opened.push(page);
			for (const handler of this.handlers) handler(page);
			return page;
		}
	}

	const made: FakeContext[] = [];
	return {
		events,
		_connection: undefined as any,
		contexts: () => made,
		async newContext() {
			const context = new FakeContext();
			made.push(context);
			return context;
		},
		async newPage() {
			const context = new FakeContext();
			made.push(context);
			return context.openPage();
		},
	};
}

/** A mouse whose move part records where it was sent. */
export function recording() {
	const seen: number[][] = [];
	return {
		seen,
		mouse: myuri({
			move: (_p, x, y) => {
				seen.push([x, y]);
			},
		}),
	};
}
