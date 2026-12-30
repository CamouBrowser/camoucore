/**
 * A launcher's browser as MCP tools: open a session, read the page as an
 * accessibility tree with refs, act on those refs, type secrets the agent
 * never sees, and hand the window to a person for the rest.
 *
 * One session is one launch, so one identity. Nothing is pooled behind a
 * session id: two tasks sharing a browser would share its fingerprint and its
 * cookies. Input goes through the launcher's `humanize` engines, which plan the
 * pointer paths, key timing and scrolling in this process.
 */
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type {
	Browser,
	BrowserContext,
	BrowserType,
	Frame,
	Locator,
	Page,
} from "playwright-core";
import { z } from "zod";

import { cursorOf } from "../launcher/_humanize_playwright.js";
import { type Capture, LiveView, type Sight } from "./live-view.js";
import {
	anyOf,
	MIN_LENGTH,
	redactValue,
	Secrets,
	UrlPattern,
} from "./secrets.js";
import { findInTree, type RefTarget, refTargets } from "./tree.js";
import { loginMatches, type Vault } from "./vaults.js";

// The package's own package.json, by name: the same from dist/ and from the repo.
const VERSION: string = createRequire(import.meta.url)(
	"camoucore/package.json",
).version;

/** What a launcher package exports for this server to drive it. */
export interface Launcher {
	PRODUCT: {
		readonly name: string;
		readonly title: string;
		readonly engine: { readonly name: "firefox" | "chromium" };
	};
	/**
	 * True when NewBrowser takes `passthrough`. A launcher without it would
	 * ignore the option and launch with an injected fingerprint, so the server
	 * asks rather than finding out from the page.
	 */
	PASSTHROUGH?: boolean;
	/** A Browser, or with `persistent_context` the profile's BrowserContext. */
	NewBrowser(
		browserType: BrowserType,
		options: Record<string, unknown>,
	): Promise<Browser | BrowserContext>;
}

/**
 * Imports a launcher by package name or path, and the Playwright browser type
 * it launches, from the Playwright the launcher itself resolves.
 */
export async function loadLauncher(
	specifier: string,
): Promise<{ launcher: Launcher; browserType: BrowserType }> {
	const module = await import(specifier);
	if (!module.PRODUCT?.engine || typeof module.NewBrowser !== "function") {
		throw new Error(
			`${specifier} does not export PRODUCT and NewBrowser, so it is not a launcher this server can drive.`,
		);
	}
	const launcher = module as Launcher;
	const playwright = createRequire(import.meta.resolve(specifier))(
		"playwright-core",
	);
	return { launcher, browserType: playwright[launcher.PRODUCT.engine.name] };
}

type EngineName = Launcher["PRODUCT"]["engine"]["name"];

/** What the server needs to know about each engine's profile directory. */
interface ProfileEngine {
	/**
	 * A file at the top of the directory, so a Chromium profile given to a
	 * Firefox launcher (or no profile at all) is refused before launch.
	 */
	marker: string;
	/**
	 * Settings a copied profile must not override, appended to a file the
	 * engine reads after the profile's own, where anything already in it stays
	 * ahead.
	 */
	forced?: { file: string; text: string };
	/**
	 * The file listing the profile's saved logins, and the key that holds each
	 * one's origin in plain text: what fill_saved_login counts before it opens
	 * the browser's login dropdown. None where the browser cannot fill them.
	 */
	savedLogins?: { file: string; origin: string };
	/**
	 * What loads the profile's extensions, left out of the copy. A Firefox
	 * profile names each add-on by its absolute path in the original, so a
	 * copy would run them from there; and the person's own extensions are not
	 * the session's: a password manager's locked inline panel takes the focus
	 * from the browser's login dropdown, so fill_saved_login filled nothing.
	 */
	extensions: string[];
	/**
	 * Where the profile keeps each site's zoom, left out of the copy.
	 * Playwright's Firefox mouse takes points in CSS pixels times the zoom,
	 * and its locators measure in CSS pixels, so on a site the person zoomed
	 * every click landed off its target, Playwright's own as well as myuri's.
	 */
	siteZoom?: string;
}

const PROFILE_ENGINE: Record<EngineName, ProfileEngine> = {
	firefox: {
		marker: "prefs.js",
		// dump() is on only as a build default, and the browser says it is ready
		// to be driven through dump(), so a profile that saved it off made every
		// launch on it wait out the timeout. The password manager is on so its
		// dropdown offers the saved logins, but never fills one on its own: a
		// password goes into a page only when fill_saved_login asks. The
		// dropdown holds only saved logins, without the rows for a generated
		// password, an email mask or an import, so its nth row is the nth login.
		forced: {
			file: "user.js",
			text: [
				["browser.dom.window.dump.enabled", true],
				["signon.rememberSignons", true],
				["signon.autofillForms", false],
				["signon.generation.enabled", false],
				["signon.firefoxRelay.feature", "disabled"],
				["signon.showAutoCompleteImport", ""],
			]
				.map(
					([pref, value]) =>
						`user_pref("${pref}", ${JSON.stringify(value)});\n`,
				)
				.join(""),
		},
		savedLogins: { file: "logins.json", origin: "hostname" },
		extensions: [
			"extensions",
			"extensions.json",
			"addonStartup.json.lz4",
			"extension-preferences.json",
			"extension-settings.json",
		],
		siteZoom: "content-prefs.sqlite",
	},
	chromium: { marker: "Local State", extensions: ["Extensions"] },
};

/**
 * What a running browser leaves in its profile to keep a second one out, and
 * caches the copy does not need. Skipping the locks is what lets a session
 * open a profile the person's own browser has open.
 */
const PROFILE_SKIP = new Set([
	"lock",
	".parentlock",
	"parent.lock",
	"SingletonLock",
	"SingletonSocket",
	"SingletonCookie",
	"cache2",
	"startupCache",
	"Cache",
	"Code Cache",
	"GPUCache",
]);

/**
 * A private copy of the person's profile for one session. The browser writes
 * to its profile (Playwright adds its own prefs), so the original is never
 * launched; what the session changes is thrown away with the copy.
 */
function copyProfile(source: string, engine: EngineName): string {
	const { marker, forced, extensions, siteZoom } = PROFILE_ENGINE[engine];
	const skip = new Set([...PROFILE_SKIP, ...extensions]);
	if (siteZoom) skip.add(siteZoom);
	if (!fs.existsSync(path.join(source, marker))) {
		throw new Error(
			`${source} has no ${marker}, so it is not a ${engine} profile directory.`,
		);
	}
	// mkdtemp makes the directory 0700: the copy holds the person's cookies.
	const copy = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-profile-"));
	fs.cpSync(source, copy, {
		recursive: true,
		filter: (from) => !skip.has(path.basename(from)),
	});
	if (forced) {
		const file = path.join(copy, forced.file);
		// A profile's own file may not end in a newline.
		const own = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
		fs.appendFileSync(
			file,
			(own && !own.endsWith("\n") ? "\n" : "") + forced.text,
		);
	}
	return copy;
}

/**
 * How many logins the profile saved for `origin`, read from the origins it
 * keeps in plain text: no login is decrypted, and none leaves the browser.
 */
function savedLoginCount(
	profile: string,
	savedLogins: NonNullable<ProfileEngine["savedLogins"]>,
	origin: string,
): number {
	const file = path.join(profile, savedLogins.file);
	if (!fs.existsSync(file)) return 0;
	const logins: Record<string, unknown>[] =
		JSON.parse(fs.readFileSync(file, "utf8")).logins ?? [];
	return logins.filter((login) => login[savedLogins.origin] === origin).length;
}

/**
 * Each of `page`'s frames that is laid out, with its box in the viewport's CSS
 * pixels. The box comes from the frame's element, which Playwright reaches
 * even where the tree does not, as in a closed shadow root in Firefox: what is
 * inside such a frame has no ref, but click_at can aim at it.
 */
async function framesOf(
	page: Page,
): Promise<{ url: string; box: Record<string, number> }[]> {
	const frames = [];
	for (const frame of page.frames()) {
		if (frame === page.mainFrame()) continue;
		// A frame that detached while it was read has nothing to aim at.
		const owner = await frame.frameElement().catch(() => null);
		if (!owner) continue;
		const box = await owner.boundingBox().catch(() => null);
		await owner.dispose();
		if (!box?.width || !box.height) continue;
		frames.push({
			url: frame.url(),
			box: {
				x: Math.round(box.x),
				y: Math.round(box.y),
				width: Math.round(box.width),
				height: Math.round(box.height),
			},
		});
	}
	return frames;
}

/**
 * The values of the fields `selector` finds in `frame`, empty ones left out.
 * Found once and read through handles: a locator per field would find it
 * again, which on a long page is ten times slower. Playwright's own queries,
 * not an aria snapshot, which would replace the refs the agent acts by; like
 * the snapshot, they reach into open shadow roots and run outside the page's
 * world.
 */
async function fieldValues(frame: Frame, selector: string): Promise<string[]> {
	const fields = await frame.locator(selector).elementHandles();
	try {
		const values = await Promise.all(
			fields.map((field) => field.inputValue().catch(() => "")),
		);
		return values.filter(Boolean);
	} finally {
		await Promise.all(fields.map((field) => field.dispose()));
	}
}

/** The values of the password fields in `frame`. */
const passwordsIn = (frame: Frame) =>
	fieldValues(frame, "input[type=password]");

/**
 * Whether text `frame` draws matches `pattern`: its text, shadow roots
 * included, and the placeholders and image alt text it shows in their place.
 * One query, so no slower than the text alone. The pattern is made of values,
 * so a failure is named without it.
 */
async function drawnMatches(frame: Frame, pattern: RegExp): Promise<boolean> {
	const count = await frame
		.locator(":root", { hasText: pattern })
		.or(frame.getByPlaceholder(pattern))
		.or(frame.getByAltText(pattern))
		.count()
		.catch(() => {
			throw new Error("The page changed while it was read.");
		});
	return count > 0;
}

/**
 * The file `name` names inside `dir`, refused if it is anything else: a path
 * out of it, a link out of it, or not a file. A path out of it is refused
 * before it is looked at, so the refusal never says what exists elsewhere.
 */
function uploadable(dir: string, name: string): string {
	const root = fs.realpathSync(dir);
	const outside = (file: string) => {
		const inside = path.relative(root, file);
		return (
			!inside ||
			inside === ".." ||
			inside.startsWith(`..${path.sep}`) ||
			path.isAbsolute(inside)
		);
	};
	const refuseOutside = () =>
		new Error(`${name} is outside the uploads directory.`);
	const named = path.resolve(root, name);
	if (outside(named)) throw refuseOutside();
	let file: string;
	try {
		file = fs.realpathSync(named);
	} catch {
		throw new Error(`There is no ${name} in the uploads directory.`);
	}
	if (outside(file)) throw refuseOutside();
	if (!fs.statSync(file).isFile()) throw new Error(`${name} is not a file.`);
	return file;
}

interface Session {
	id: string;
	/** Closes the browser, and removes a profile copy. */
	close(): Promise<void>;
	/** Every open tab, oldest first; `page` is the one the tools act on. */
	pages: Page[];
	page: Page;
	visible: boolean;
	/** Whether it runs on a copy of the person's profile, saved logins and all. */
	profile: boolean;
	/**
	 * Every value a password field of the session has held: one the browser
	 * filled from a saved login, or the person typed during a hand_off. No
	 * configured secret names them, so they are kept out of every result here.
	 */
	passwords: Set<string>;
	/**
	 * Those of them first read since a tool last started or ended: the live view
	 * reads the fields as they are typed into, so each may be part of a password.
	 */
	unfinished: Set<string>;
	/** A main-frame URL outside the allowed domains, not yet reported. */
	blocked?: string;
	/**
	 * What the snapshots since the page last changed URL said each ref was, so
	 * a ref whose node the page has since replaced (a re-render, a list that
	 * redraws as the pointer crosses it) can be found again by role and name.
	 */
	refs: Map<string, RefTarget>;
	/** The URL those refs were read on; another page's refs are not looked up. */
	refsUrl: string;
	/**
	 * Secrets being typed or filled in now. A field holding part of one matches
	 * no check, so the page is not shown as pixels until the entry is over; or,
	 * for one going into a password field, `dots`, while it is not one.
	 */
	entering: Set<{ dots?: Locator | undefined }>;
	/** How many entries have begun, so that a capture one overlapped is dropped. */
	entered: number;
}

const HIDDEN_PASSWORD = "<hidden password>";
const HOLDS_PASSWORD =
	"The page holds a password, so it cannot be shown as pixels.";

/** How long the browser's login dropdown takes to open, and to follow a key. */
const DROPDOWN_OPENS_MS = 1000;
const DROPDOWN_KEY_MS = 300;

/**
 * How long after an action the browser may take to begin a navigation it
 * asked for, as Playwright's MCP waits: a link's begins a moment after the
 * press. Its request can go out seconds later, after a slow proxy lookup.
 */
const SETTLE_MS = 500;
/** How long a navigation that began may take to commit, and then to load. */
const NAVIGATION_MS = 10_000;

/**
 * Runs `act`, then waits for a navigation of `page` it started to commit and
 * load. Playwright's own click waits so, but a humanized click is moves and
 * presses, which wait for nothing: without this, the URL a tool answers with,
 * and the page the next call reads, can be the page the action left.
 *
 * The browser tells Playwright of a main-frame navigation as it begins, before
 * its request goes out, and Playwright lets nothing look at the page until it
 * commits or ends without a page (a 204, a download, a failure). `waitFor` is
 * such a look, and changes nothing.
 */
async function settled<R>(page: Page, act: () => Promise<R>): Promise<R> {
	let navigated = false;
	const onNavigated = (frame: Frame) => {
		if (frame === page.mainFrame()) navigated = true;
	};
	page.on("framenavigated", onNavigated);
	try {
		const result = await act();
		await sleep(SETTLE_MS);
		await page
			.locator(":root")
			.waitFor({ state: "attached", timeout: NAVIGATION_MS })
			.catch(() => {});
		// A page that is slow to load is still where the action led.
		if (navigated) {
			await page
				.waitForLoadState("load", { timeout: NAVIGATION_MS })
				.catch(() => {});
		}
		return result;
	} finally {
		page.off("framenavigated", onNavigated);
	}
}

/**
 * The page's accessibility tree, with what any password field holds hidden: a
 * field's value is in the tree, masked or not, and one the person typed during
 * a hand_off, or the browser filled in, is no configured secret to redact.
 */
async function treeOf(
	page: Page,
	secrets: Secrets,
	{
		root,
		depth,
	}: { root?: Locator | undefined; depth?: number | undefined } = {},
): Promise<string> {
	let tree = await (root ?? page).ariaSnapshot({
		mode: "ai",
		...(depth === undefined ? {} : { depth }),
	});
	for (const frame of page.frames()) {
		for (const value of await passwordsIn(frame)) {
			// A configured secret keeps its name, from the redaction of every result.
			if (!secrets.contains(value)) {
				tree = redactValue(tree, value, HIDDEN_PASSWORD);
			}
		}
	}
	return tree;
}

/** Roles getByRole cannot select by, though a snapshot names them. */
const UNSELECTABLE_ROLES = new Set(["generic", "text", "none", "presentation"]);

/**
 * The element a snapshot's ref names. Playwright's aria-ref holds the very
 * node the snapshot saw, so once the page replaces that node (a re-render, a
 * listbox that redraws its options as the pointer crosses them on the way to
 * one) it matches nothing, and an action waits out its whole timeout for it.
 * A ref whose role and name pick out one element in its frame is therefore
 * acted on through a role locator, which Playwright finds afresh at each step
 * and so survives a re-render mid-click; a ref that has lost its node is found
 * again the same way, or refused at once rather than after the timeout.
 */
async function resolveRef(session: Session, ref: string): Promise<Locator> {
	const { page } = session;
	const exact = page.locator(`aria-ref=${ref}`);
	const target =
		page.url() === session.refsUrl ? session.refs.get(ref) : undefined;
	const byRole = (frame: Frame) =>
		frame.getByRole(target?.role as Parameters<Frame["getByRole"]>[0], {
			name: target?.name,
			exact: true,
		});
	const selectable = target && !UNSELECTABLE_ROLES.has(target.role);
	const count = (locator: Locator) => locator.count().catch(() => 0);
	if ((await count(exact)) > 0) {
		if (!selectable) return exact;
		const handle = await exact
			.elementHandle({ timeout: 1000 })
			.catch(() => null);
		const frame = await handle?.ownerFrame();
		if (!handle || !frame) return exact;
		const found = byRole(frame);
		const same =
			(await count(found)) === 1 &&
			(await found
				.evaluate((element, node) => element === node, handle)
				.catch(() => false));
		await handle.dispose();
		return same ? found : exact;
	}
	const what = target ? ` (${target.role} ${JSON.stringify(target.name)})` : "";
	if (selectable) {
		// The node was replaced: the one element with the same role and name, in
		// the frame the ref came from (an e-ref is the top frame's, an f-ref a
		// frame's inside it).
		const main = page.mainFrame();
		const frames = /^e\d+$/.test(ref)
			? [main]
			: page.frames().filter((frame) => frame !== main);
		const hits: Locator[] = [];
		let total = 0;
		for (const frame of frames) {
			const found = byRole(frame);
			const n = await count(found);
			if (n) hits.push(found);
			total += n;
		}
		if (total === 1) return hits[0];
		if (total > 1) {
			throw new Error(
				`Ref ${ref}${what} is gone from the page, and ${total} elements now match it. Take a new snapshot.`,
			);
		}
	}
	throw new Error(
		`Ref ${ref}${what} is not on the page: it changed since the snapshot. Take a new snapshot.`,
	);
}

export interface ServerOptions {
	/**
	 * The person's own browser profile, which a session opened with
	 * `profile: true` runs on a copy of; without one, that is refused.
	 */
	profile?: string;
	secrets?: Secrets;
	/** URL patterns, as for secrets, that pages may load; empty allows any. */
	allowedDomains?: string[];
	/**
	 * The one directory upload_file may attach files from; without one there
	 * is no upload_file, since a page could otherwise be sent any file here.
	 */
	uploads?: string;
	/**
	 * The person's password manager, which fill_vault_login signs in from;
	 * without one there is no fill_vault_login.
	 */
	vault?: Vault;
	/** Serves each session as a page a person can watch it on (live-view.ts). */
	liveView?: boolean;
}

type Content =
	| { type: "text"; text: string }
	| { type: "image"; data: string; mimeType: string };
type ToolResult = { content: Content[]; isError?: boolean };

export function createServer(
	launcher: Launcher,
	browserType: BrowserType,
	{
		secrets = new Secrets({}),
		allowedDomains = [],
		profile,
		uploads,
		vault,
		liveView = false,
	}: ServerOptions = {},
): { server: McpServer; closeAll(): Promise<void> } {
	const { PRODUCT } = launcher;
	const sessions = new Map<string, Session>();
	let viewing: Promise<LiveView> | undefined;
	/** The live view once started, which the tools show their presses in. */
	let view: LiveView | undefined;
	/**
	 * The live view, started with the first session so that a server nobody
	 * uses opens no port. A start that failed is tried again by the next one.
	 */
	function startLiveView(): Promise<LiveView> {
		viewing ??= LiveView.start(PRODUCT.title).then(
			(started) => {
				view = started;
				return started;
			},
			(error) => {
				viewing = undefined;
				throw error;
			},
		);
		return viewing;
	}
	const allowed = allowedDomains.map((pattern) => new UrlPattern(pattern));
	const isAllowed = (url: string) =>
		!allowed.length ||
		url === "about:blank" ||
		allowed.some((pattern) => pattern.matches(url));

	// Every result passes through redaction, so a secret the page shows back
	// (a field's value in the snapshot, an echo in an error) reaches the model
	// as <secret:name>.
	const answer = (value: object, extra: Content[] = []): ToolResult => ({
		content: [
			{ type: "text", text: secrets.redact(JSON.stringify(value, null, 2)) },
			...extra,
		],
	});
	const refuse = (error: unknown): ToolResult => {
		const failure = error as Error;
		const text = JSON.stringify(
			{ error: failure.name, message: failure.message },
			null,
			2,
		);
		return {
			content: [{ type: "text", text: secrets.redact(text) }],
			isError: true,
		};
	};

	/** Tracks a tab and keeps its main frame inside the allowed domains. */
	function watch(session: Session, page: Page): void {
		session.pages.push(page);
		page.on("close", () => {
			session.pages = session.pages.filter((open) => open !== page);
			if (session.page === page && session.pages.length) {
				session.page = session.pages[session.pages.length - 1];
			}
		});
		page.on("framenavigated", (frame) => {
			if (frame !== page.mainFrame()) return;
			navigations.set(page, (navigations.get(page) ?? 0) + 1);
			if (isAllowed(frame.url())) return;
			// Already on its way back: keepInside saw the URL first and reported it.
			if (!leaving.has(page)) session.blocked = frame.url();
			void sendBack(page);
		});
	}

	// One navigation back per page: a second goto would interrupt the first.
	const leaving = new WeakMap<Page, Promise<void>>();
	/** How often each tab's main frame has navigated: a capture spanning one shows two pages. */
	const navigations = new WeakMap<Page, number>();
	function sendBack(page: Page): Promise<void> {
		let back = leaving.get(page);
		if (!back) {
			back = page
				.goto("about:blank")
				.then(
					() => {},
					() => {},
				)
				.finally(() => leaving.delete(page));
			leaving.set(page, back);
		}
		return back;
	}

	/** A tool on an open session: an unknown id and any failure are refusals. */
	function onSession<A extends { session_id: string }>(
		work: (session: Session, args: A) => Promise<ToolResult>,
	): (args: A) => Promise<ToolResult> {
		return async (args) => {
			const session = sessions.get(args.session_id);
			if (!session) {
				return refuse(
					new Error(
						`No open session ${args.session_id}. session_open starts one.`,
					),
				);
			}
			// Before and after the work, so a password the page held at either
			// end, and echoed into a title, a URL or an error, is kept out.
			await notePasswords(session);
			try {
				// Before and after, since a click's navigation can commit after the
				// click returns: no tool reads or acts on a page outside the domains.
				await keepInside(session);
				const result = await work(session, args);
				await keepInside(session);
				return await hidePasswords(session, result);
			} catch (error) {
				// A navigation off the domains that commits during the work detaches
				// the frames it was reading; that, not the detach, is what failed.
				try {
					await keepInside(session);
				} catch (outside) {
					return await hidePasswords(session, refuse(outside));
				}
				return await hidePasswords(session, refuse(error));
			}
		};
	}

	/**
	 * Adds `values` to the session's passwords, each in place of the parts of it
	 * read while it was typed: kept, "pass" would hide that word everywhere.
	 */
	function learn(session: Session, values: string[]): void {
		const { passwords, unfinished } = session;
		for (const value of values) {
			for (const part of unfinished) {
				// Still in a field of its own, it is a whole password.
				if (!value.startsWith(part) || values.includes(part)) continue;
				unfinished.delete(part);
				passwords.delete(part);
			}
			if (passwords.has(value)) continue;
			passwords.add(value);
			unfinished.add(value);
		}
	}

	/**
	 * Adds what the session's password fields hold to its passwords. A frame
	 * that detaches or a tab that closes while it is read holds none.
	 */
	async function notePasswords(session: Session): Promise<void> {
		for (const page of session.pages) {
			for (const frame of page.frames()) {
				learn(session, await passwordsIn(frame).catch(() => []));
			}
		}
		session.unfinished.clear();
	}

	/**
	 * `result` with every password the session has held, in every form, as
	 * <hidden password>. One shorter than a configured secret may be would
	 * mangle ordinary text, so only a snapshot's field hides it (treeOf).
	 */
	async function hidePasswords(
		session: Session,
		result: ToolResult,
	): Promise<ToolResult> {
		await notePasswords(session);
		return {
			...result,
			content: result.content.map((part) =>
				part.type === "text"
					? { ...part, text: withoutPasswords(session, part.text) }
					: part,
			),
		};
	}

	/** `text` with each password the session has held, in every form, hidden. */
	function withoutPasswords(session: Session, text: string): string {
		return [...session.passwords]
			.filter((value) => value.length >= MIN_LENGTH && !secrets.contains(value))
			.sort((a, b) => b.length - a.length)
			.reduce(
				(hidden, value) => redactValue(hidden, value, HIDDEN_PASSWORD),
				text,
			);
	}

	async function keepInside(session: Session): Promise<void> {
		const url = session.page.url();
		const blocked = session.blocked ?? (isAllowed(url) ? undefined : url);
		if (!blocked) return;
		session.blocked = undefined;
		if (!isAllowed(url)) await sendBack(session.page);
		throw new Error(
			`The page went to ${blocked}, outside the allowed domains, and was sent back to about:blank.`,
		);
	}

	/** Whether a page could be shown as pixels when it was read. */
	interface Check {
		page: Page;
		/** Its URL when it was read. */
		url: string;
		/** How often its main frame had navigated. */
		navigations: number;
		/** How many secret entries the session had begun. */
		entered: number;
		/** Whether a password field held a password, which it draws as dots. */
		dots: boolean;
		/** Why it could not be shown, when it could not. */
		hidden?: string | undefined;
	}

	/**
	 * Pixels cannot be redacted, so a page is not shown while a secret or a
	 * password the session has seen could be read off it, nor off the allowed
	 * domains, nor while a secret is being entered where it shows. The URL, the
	 * navigations and the entries are read last, once the reads before them
	 * have let a navigation's news arrive.
	 */
	async function check(session: Session, page: Page): Promise<Check> {
		const shows = await entryShows(session);
		const dots = !shows && (await holdsPassword(session, page));
		const held = shows ? undefined : await readableValue(session, page);
		// Again, for an entry that began meanwhile.
		const entering = shows || (await entryShows(session));
		const url = page.url();
		const hidden = entering
			? "A secret is being entered, so the page cannot be shown as pixels."
			: (held ??
				(isAllowed(url)
					? undefined
					: "The page is outside the allowed domains, so it cannot be shown as pixels."));
		return {
			page,
			url,
			navigations: navigations.get(page) ?? 0,
			entered: session.entered,
			dots,
			hidden,
		};
	}

	/** Whether nothing a capture between `before` and `after` shows went unchecked. */
	const unbroken = (before: Check, after: Check) =>
		after.navigations === before.navigations &&
		after.entered === before.entered;

	/**
	 * Runs `enter`, which puts a secret or a saved password into the page,
	 * with the page's pixels withheld throughout.
	 */
	async function entering<R>(
		session: Session,
		enter: () => Promise<R>,
		dots?: Locator,
	): Promise<R> {
		const entry = { dots };
		session.entering.add(entry);
		session.entered++;
		try {
			return await enter();
		} finally {
			session.entering.delete(entry);
		}
	}

	/** Whether a secret is being entered where it shows. */
	async function entryShows(session: Session): Promise<boolean> {
		for (const { dots } of session.entering) {
			// Gone from the page counts as showing: what replaced it is unknown.
			if (!dots || !(await isPasswordField(dots, 250).catch(() => false)))
				return true;
		}
		return false;
	}

	/** Whether `page`'s password fields hold any, each added to the session's passwords. */
	async function holdsPassword(session: Session, page: Page): Promise<boolean> {
		let holds = false;
		for (const frame of page.frames()) {
			const held = await passwordsIn(frame);
			learn(session, held);
			if (held.length) holds = true;
		}
		return holds;
	}

	/**
	 * Why a secret or a password the session has seen could be read off `page`,
	 * if one could: in a field that shows it, or in what the page draws as text.
	 */
	async function readableValue(
		session: Session,
		page: Page,
	): Promise<string | undefined> {
		let found: string | undefined;
		const seen = [...session.passwords].filter(
			(value) => !secrets.contains(value),
		);
		const secretText = secrets.textPattern();
		// One too short to look for in text is still a field's whole value.
		const seenText = anyOf(seen.filter((value) => value.length >= MIN_LENGTH));
		if (!secretText && !seen.length) return undefined;
		for (const frame of page.frames()) {
			const fields = await fieldValues(
				frame,
				"input:not([type=password]), textarea",
			);
			if (
				secretText &&
				(fields.some((field) => secretText.test(field)) ||
					(await drawnMatches(frame, secretText)))
			) {
				return "The page holds a secret, so it cannot be shown as pixels.";
			}
			if (
				!found &&
				(fields.some(
					(field) => seen.includes(field) || seenText?.test(field),
				) ||
					(seenText && (await drawnMatches(frame, seenText))))
			) {
				found = HOLDS_PASSWORD;
			}
		}
		return found;
	}

	/**
	 * A capture of `page` for the agent, between two checks, or why it cannot be
	 * shown: also while a password field holds a password, dots or not. None
	 * when the page navigated meanwhile, since neither check read what the
	 * capture may show.
	 */
	async function pixels(
		session: Session,
		page: Page,
		options: Parameters<Page["screenshot"]>[0],
	): Promise<{ image: Buffer } | { hidden: string } | undefined> {
		const refusal = ({ hidden, dots }: Check) =>
			hidden ?? (dots ? HOLDS_PASSWORD : undefined);
		const before = await check(session, page);
		let hidden = refusal(before);
		if (hidden) return { hidden };
		const image = await page.screenshot(options);
		const after = await check(session, page);
		hidden = refusal(after);
		if (hidden) return { hidden };
		return unbroken(before, after) ? { image } : undefined;
	}

	/**
	 * The live view's frames, smaller than a screenshot and in CSS pixels, each
	 * between two checks: the one after a frame is the one before the next. A
	 * frame like the last one shown reveals nothing new, so it is neither
	 * checked nor sent. Each look names the URL of what it shows, read with
	 * the check that clears it, as the tools name it: the URL changes with the
	 * frame, not before it.
	 */
	function liveFrames(session: Session): Capture {
		let last: Check | undefined;
		let shown: Buffer | undefined;
		const read = async (page: Page): Promise<Check> => {
			last = await check(session, page);
			// Once it can be shown again, its first frame is sent, whatever it was.
			if (last.hidden) shown = undefined;
			return last;
		};
		const sight = ({ url, hidden }: Check, jpeg?: Buffer): Sight => ({
			url: withoutPasswords(session, secrets.redact(url)),
			frame: hidden ? { hidden } : jpeg && { jpeg },
		});
		return async (signal) => {
			const page = session.page;
			const before =
				last?.page === page && !last.hidden ? last : await read(page);
			// Given up while the page hung: once it answers, it owes no captures.
			signal.throwIfAborted();
			if (before.hidden) return sight(before);
			const navigated = navigations.get(page);
			const image = await page.screenshot({
				type: "jpeg",
				quality: 70,
				scale: "css",
				timeout: 5000,
			});
			const same = shown?.equals(image);
			if (
				same &&
				(navigations.get(page) !== navigated || page.url() === before.url)
			) {
				// No new pixels to check, but a password put in a field that does
				// not show is learned, to hide it once the page shows it as text.
				await holdsPassword(session, page);
				return {};
			}
			// A new URL is named only once the page is read, even over the same
			// pixels: a password its script put there is then one to hide.
			const after = await read(page);
			if (after.hidden || same) return sight(after);
			if (!unbroken(before, after)) return {};
			shown = image;
			return sight(after, image);
		};
	}

	/**
	 * Clicks `target`, an element or a point of the viewport, and shows the press
	 * in the live view, where the pointer is.
	 */
	async function click(
		session: Session,
		target: Locator | { x: number; y: number },
	): Promise<void> {
		const { mouse } = session.page;
		await pressing(session, () =>
			"x" in target ? mouse.click(target.x, target.y) : target.click(),
		);
		view?.press(session.id);
	}

	/**
	 * A press that closes its own tab, as a popup's last button does, rejects
	 * although it landed. It did not fail while the session has a tab left.
	 */
	async function pressing(
		session: Session,
		press: () => Promise<void>,
	): Promise<void> {
		const { page } = session;
		try {
			await press();
		} catch (error) {
			if (!page.isClosed() || session.page === page) throw error;
		}
	}

	/** Where the tools act after a press on `page`, which may have closed it. */
	const whereNow = (session: Session, page: Page) => ({
		url: session.page.url(),
		...(session.page === page
			? {}
			: {
					tab_closed: `This closed its tab. The tools now act on tab ${session.pages.indexOf(session.page)}.`,
				}),
	});

	const isPasswordField = async (target: Locator, timeout?: number) =>
		(await target.getAttribute("type", timeout ? { timeout } : {})) ===
		"password";

	/**
	 * Types `text` into `target` key by key, as a person does, and with `submit`
	 * presses Enter. Text the server hides goes in with the page's pixels
	 * withheld, since the field holds only part of it until the last key, which
	 * no check finds; but not while it goes into a password field, which draws
	 * dots until the page turns it to text.
	 */
	async function typeInto(
		session: Session,
		target: Locator,
		text: string,
		submit = false,
	): Promise<void> {
		const enter = async () => {
			await click(session, target);
			await target.pressSequentially(text);
			if (submit) await target.press("Enter");
		};
		const hides = withoutPasswords(session, secrets.redact(text)) !== text;
		const dots = hides && (await isPasswordField(target)) ? target : undefined;
		await settled(session.page, () =>
			hides ? entering(session, enter, dots) : enter(),
		);
	}

	const locate = (session: Session, ref: string) => resolveRef(session, ref);
	const sessionId = z.string().describe("From session_open.");
	const ref = z
		.string()
		.describe("An element ref, like e12, from the latest snapshot.");

	// The person's saved logins, where the browser can fill them from its profile.
	const savedLogins =
		profile && PROFILE_ENGINE[PRODUCT.engine.name].savedLogins;

	const server = new McpServer(
		{ name: `${PRODUCT.name}-mcp`, version: VERSION },
		{
			instructions:
				`A ${PRODUCT.title} browser. session_open, then navigate, snapshot to read the page and ` +
				"get refs, and click, type, select, scroll and hover by ref; click_at clicks a point, for " +
				"what has no ref, such as inside a frame the snapshot lists by its box. On a large page, snapshot " +
				"with `find` or `ref` to read only the part you need. Type a password or " +
				"one-time code only with type_secret, by name: you never see the values, and the " +
				"person must never be asked to paste one into the chat. For a secret that is not " +
				"configured, payment details, or anything you should not do yourself, hand_off the " +
				"window to the person. Always session_close when done." +
				(secrets.empty
					? " No secrets are configured."
					: ` Secrets, by the URLs they may be typed on: ${JSON.stringify(secrets.names())}.`) +
				(allowed.length
					? ` Pages may load only: ${allowedDomains.join(", ")}.`
					: "") +
				(uploads
					? ` upload_file attaches files from ${uploads}, by name.`
					: "") +
				(savedLogins
					? " In a session opened with profile: true, sign in with fill_saved_login: the browser " +
						"fills the person's saved login, and you never see its password."
					: "") +
				(vault
					? ` Sign in with fill_vault_login, from the person's ${vault.title}: the login goes ` +
						"into the page without your seeing its password or one-time code."
					: "") +
				(liveView
					? " session_open gives each session a live_view URL, a page the person can watch it on: " +
						"give it to them, or open it in a browser panel they can see if they ask, and close " +
						"that panel when you session_close: a page cannot close itself. It hides the page " +
						"while a password or a secret could be read off it."
					: ""),
		},
	);

	server.registerTool(
		"session_open",
		{
			title: "Open a browser session",
			description:
				"Launch one browser with a fresh identity. `os` is the identity's OS; left out, " +
				"it is this machine's. A standard build refuses another OS, whose fingerprint leaks, " +
				"unless the person accepts that and `i_know_what_im_doing` is true; a Pro build also renders " +
				"Windows on Linux. `visible` opens a window a person can see and take over with " +
				"hand_off. `humanize` (default true) moves, types and scrolls like a person; false " +
				"sends each action as Playwright does, which is faster and easier to detect. " +
				"`passthrough` launches with this machine's own fingerprint instead of a drawn one." +
				(profile
					? " `profile` runs on a copy of the person's own browser profile, signed in where " +
						"they are; nothing the session changes is saved back. Use passthrough with it, " +
						"since the sites know that profile with this machine's fingerprint."
					: ""),
			inputSchema: {
				os: z.enum(["windows", "macos", "linux"]).optional(),
				i_know_what_im_doing: z.boolean().optional(),
				visible: z.boolean().optional(),
				humanize: z.boolean().optional(),
				passthrough: z.boolean().optional(),
				...(profile ? { profile: z.boolean().optional() } : {}),
			},
			annotations: { title: "Open a browser session", openWorldHint: true },
		},
		async (args: {
			os?: "windows" | "macos" | "linux" | undefined;
			i_know_what_im_doing?: boolean | undefined;
			visible?: boolean | undefined;
			humanize?: boolean | undefined;
			passthrough?: boolean | undefined;
			profile?: boolean | undefined;
		}) => {
			const {
				os: identityOs,
				visible = false,
				humanize = true,
				passthrough = false,
			} = args;
			let copy: string | undefined;
			let closing = false;
			/**
			 * Never throws: it runs from the browser's own events, where a throw
			 * would take the server down. A copy left behind holds the person's
			 * cookies, so it is named.
			 */
			const removeCopy = async () => {
				const dir = copy;
				if (!dir) return;
				copy = undefined;
				await fs.promises
					.rm(dir, {
						recursive: true,
						force: true,
						maxRetries: 5,
						retryDelay: 200,
					})
					.catch((error: Error) =>
						console.error(
							`camoucore-mcp: could not remove the profile copy ${dir}: ${error.message}`,
						),
					);
			};
			try {
				if (passthrough && !launcher.PASSTHROUGH) {
					throw new Error(
						`This ${PRODUCT.title} launcher does not take passthrough, so it would launch ` +
							"with an injected fingerprint. A release that exports PASSTHROUGH does.",
					);
				}
				if (passthrough && identityOs !== undefined) {
					throw new Error(
						"passthrough launches with this machine's own OS, so it takes no `os`.",
					);
				}
				if (args.profile) {
					if (!profile) throw new Error("No profile is configured.");
					copy = copyProfile(profile, PRODUCT.engine.name);
				}
				// Before the launch, so a port that cannot be opened leaves no browser running.
				if (liveView) await startLiveView();
				const launched = await launcher.NewBrowser(browserType, {
					headless: !visible,
					humanize,
					...(identityOs === undefined ? {} : { os: identityOs }),
					...(args.i_know_what_im_doing ? { i_know_what_im_doing: true } : {}),
					...(passthrough ? { passthrough: true } : {}),
					...(copy ? { persistent_context: true, user_data_dir: copy } : {}),
				});
				// A persistent launch is its profile's context, and opens with its tabs.
				const context: BrowserContext | undefined = copy
					? (launched as BrowserContext)
					: undefined;
				const browser = context ? undefined : (launched as Browser);
				const page = context
					? (context.pages()[0] ?? (await context.newPage()))
					: await (browser as Browser).newPage();
				const session: Session = {
					id: randomUUID(),
					// The copy goes once close() returns, when the browser has
					// stopped writing to it.
					close: async () => {
						closing = true;
						try {
							await (context ?? (browser as Browser)).close();
						} finally {
							await removeCopy();
						}
					},
					pages: [],
					page,
					visible,
					profile: Boolean(copy),
					passwords: new Set(),
					unfinished: new Set(),
					refs: new Map(),
					refsUrl: "",
					entering: new Set(),
					entered: 0,
				};
				// A profile that restores its tabs can open with several. One that a
				// link or script opens later is added too; switch_tab moves to any.
				for (const open of page.context().pages()) watch(session, open);
				page.context().on("page", (opened) => watch(session, opened));
				// These loaded before the guard was listening.
				await Promise.all(
					session.pages.filter((open) => !isAllowed(open.url())).map(sendBack),
				);
				sessions.set(session.id, session);
				view?.watch(session.id, {
					start: () => liveFrames(session),
					pointer: () => cursorOf(session.page),
				});
				const ended = () => {
					sessions.delete(session.id);
					view?.end(session.id);
					if (!closing) void removeCopy();
				};
				if (context) context.on("close", ended);
				else (browser as Browser).on("disconnected", ended);
				return answer({
					session_id: session.id,
					...(view ? { live_view: view.url(session.id) } : {}),
				});
			} catch (error) {
				await removeCopy();
				return refuse(error);
			}
		},
	);

	// A web page only: file:, about:, data: and javascript: URLs would hand the
	// agent the machine's files and the browser's own internals.
	const webUrl = z
		.string()
		.url()
		.refine((url) => ["http:", "https:"].includes(new URL(url).protocol), {
			message: "navigate takes an http or https URL",
		});

	server.registerTool(
		"navigate",
		{
			title: "Navigate",
			description: "Go to an http or https URL and wait for it to load.",
			inputSchema: { session_id: sessionId, url: webUrl },
			annotations: { title: "Navigate", openWorldHint: true },
		},
		onSession(async (session, { url }: { session_id: string; url: string }) => {
			if (!isAllowed(url)) {
				throw new Error(
					`${url} is outside the allowed domains: ${allowedDomains.join(", ")}.`,
				);
			}
			const response = await session.page.goto(url);
			return answer({
				url: session.page.url(),
				title: await session.page.title(),
				status: response?.status() ?? null,
			});
		}),
	);

	server.registerTool(
		"snapshot",
		{
			title: "Snapshot",
			description:
				"The page as an accessibility tree, with a ref on every element: read this rather " +
				"than a screenshot. Refs last until the page changes URL, even when it redraws them. Read only what " +
				"you need: `ref` gives one element's subtree, `depth` stops that many levels down, " +
				"and `find` keeps only the lines containing its text (ignoring case), under their " +
				"named ancestors. Without `ref`, `frames` lists the page's frames with their boxes " +
				"in viewport CSS pixels: inside one the tree does not reach, such as a widget in a " +
				"closed shadow root in Firefox, click_at can still aim.",
			inputSchema: {
				session_id: sessionId,
				ref: z
					.string()
					.optional()
					.describe("Only this element and what is inside it."),
				depth: z.number().int().min(1).optional(),
				find: z.string().min(1).optional(),
			},
			annotations: {
				title: "Snapshot",
				readOnlyHint: true,
				openWorldHint: true,
			},
		},
		onSession(
			async (
				session,
				args: {
					session_id: string;
					ref?: string | undefined;
					depth?: number | undefined;
					find?: string | undefined;
				},
			) => {
				const url = session.page.url();
				const root = args.ref ? await resolveRef(session, args.ref) : undefined;
				const tree = await treeOf(session.page, secrets, {
					root,
					depth: args.depth,
				});
				// Kept here only, to find an element again once its node is replaced.
				if (url !== session.refsUrl) session.refs = new Map();
				session.refsUrl = url;
				for (const [ref, target] of refTargets(tree)) {
					session.refs.set(ref, target);
				}
				// Searched once redacted, so `find` cannot test for a secret's value.
				let snapshot = secrets.redact(tree);
				if (args.find !== undefined) {
					snapshot =
						findInTree(snapshot, args.find) ||
						`Nothing here contains ${JSON.stringify(args.find)}.`;
				}
				const result: Record<string, unknown> = {
					url,
					title: await session.page.title(),
					...(session.pages.length > 1 ? { tabs: session.pages.length } : {}),
					...(secrets.empty ? {} : { secrets_here: secrets.namesFor(url) }),
					snapshot,
				};
				if (args.ref === undefined) {
					const frames = await framesOf(session.page);
					if (frames.length) result.frames = frames;
				}
				return answer(result);
			},
		),
	);

	server.registerTool(
		"click",
		{
			title: "Click",
			description: "Click an element by ref.",
			inputSchema: { session_id: sessionId, ref },
			annotations: { title: "Click", openWorldHint: true },
		},
		onSession(async (session, args: { session_id: string; ref: string }) => {
			const { page } = session;
			const target = await locate(session, args.ref);
			await settled(page, () => click(session, target));
			return answer({ clicked: args.ref, ...whereNow(session, page) });
		}),
	);

	server.registerTool(
		"click_at",
		{
			title: "Click at a point",
			description:
				"Click a point of the viewport, in CSS pixels from its top left, as a person would: for " +
				"what has no ref, such as a widget inside a frame `snapshot` lists only by its box. Aim " +
				"by ref where there is one.",
			inputSchema: {
				session_id: sessionId,
				x: z.number().min(0),
				y: z.number().min(0),
			},
			annotations: { title: "Click at a point", openWorldHint: true },
		},
		onSession(
			async (session, args: { session_id: string; x: number; y: number }) => {
				const { page } = session;
				const { width, height } = await page.evaluate(() => ({
					width: innerWidth,
					height: innerHeight,
				}));
				// The browser drops a press outside the viewport without a word.
				if (args.x >= width || args.y >= height) {
					throw new Error(
						`(${args.x}, ${args.y}) is outside the ${width}x${height} viewport, so nothing was clicked. Scroll it into view.`,
					);
				}
				await settled(page, () => click(session, args));
				return answer({
					clicked: { x: args.x, y: args.y },
					...whereNow(session, page),
				});
			},
		),
	);

	server.registerTool(
		"type",
		{
			title: "Type",
			description:
				"Type into an element by ref, key by key. `submit` presses Enter afterwards.",
			inputSchema: {
				session_id: sessionId,
				ref,
				text: z.string(),
				submit: z.boolean().optional(),
			},
			annotations: { title: "Type", openWorldHint: true },
		},
		onSession(
			async (
				session,
				args: {
					session_id: string;
					ref: string;
					text: string;
					submit?: boolean | undefined;
				},
			) => {
				if (/<secret[:>]/.test(args.text)) {
					throw new Error(
						"type sends its text as written. type_secret types a secret by name.",
					);
				}
				const target = await locate(session, args.ref);
				await typeInto(session, target, args.text, args.submit);
				return answer({ typed: args.ref, url: session.page.url() });
			},
		),
	);

	if (!secrets.empty) {
		server.registerTool(
			"type_secret",
			{
				title: "Type a secret",
				description:
					"Type a configured secret into an element by ref, key by key, without seeing it. " +
					"Only on a field whose frame is at a URL the secret is configured for; a one-time " +
					"code secret types the current code. `submit` presses Enter afterwards.",
				inputSchema: {
					session_id: sessionId,
					ref,
					name: z.string().describe("The secret's name, as configured."),
					submit: z.boolean().optional(),
				},
				annotations: { title: "Type a secret", openWorldHint: true },
			},
			onSession(
				async (
					session,
					args: {
						session_id: string;
						ref: string;
						name: string;
						submit?: boolean | undefined;
					},
				) => {
					const target = await locate(session, args.ref);
					// The frame the keys go to, which for a field in an iframe is
					// not the page's URL.
					const handle = await target.elementHandle();
					const frame = await handle.ownerFrame();
					await handle.dispose();
					if (!frame) throw new Error(`${args.ref} is no longer in the page.`);
					const value = secrets.valueFor(args.name, frame.url());
					await typeInto(session, target, value, args.submit);
					return answer({ typed_secret: args.name, ref: args.ref });
				},
			),
		);
	}

	if (profile && savedLogins) {
		server.registerTool(
			"fill_saved_login",
			{
				title: "Fill a saved login",
				description:
					"In a profile session, have the browser fill a login form from the person's saved " +
					"logins, choosing from its own login dropdown: the password goes into the page " +
					"without your seeing it, and stays hidden in everything returned. `ref` is the " +
					"username field (or the password field of a form without one). `username` picks " +
					"one of several saved logins for the site; without it the first is filled. The " +
					"result names the username filled and how many the site has.",
				inputSchema: {
					session_id: sessionId,
					ref,
					username: z.string().optional(),
				},
				annotations: { title: "Fill a saved login", openWorldHint: true },
			},
			onSession(
				async (
					session,
					args: {
						session_id: string;
						ref: string;
						username?: string | undefined;
					},
				) => {
					if (!session.profile) {
						throw new Error(
							"Only a session opened with profile: true has the person's saved logins.",
						);
					}
					const target = await locate(session, args.ref);
					const handle = await target.elementHandle();
					const frame = await handle.ownerFrame();
					await handle.dispose();
					if (!frame) throw new Error(`${args.ref} is no longer in the page.`);
					const isPassword = await isPasswordField(target);
					if (args.username !== undefined && isPassword) {
						throw new Error(
							"A login is picked by username from the username field: give its ref.",
						);
					}
					// The browser matches a login to the origin of the field's frame.
					const origin = new URL(frame.url()).origin;
					const count = savedLoginCount(profile, savedLogins, origin);
					// Without a saved login there is no dropdown, and the Enter that
					// would pick from it submits the form instead.
					if (!count) {
						throw new Error(
							`The profile has no saved login for ${origin}. hand_off lets the person sign in.`,
						);
					}
					// Empty fields: the dropdown then lists every login for the site, in
					// the same order each time, and a password after Enter is one it filled.
					const clear = async () => {
						if (await target.inputValue()) await target.fill("");
						for (const field of await frame
							.locator("input[type=password]")
							.all()) {
							if (await field.inputValue()) await field.fill("");
						}
					};
					const keyboard = session.page.keyboard;
					const tries = args.username === undefined ? 1 : count;
					// The page is not shown until the login is in, nor while one the
					// agent did not ask for is cleared again.
					return entering(session, async () => {
						for (let row = 1; row <= tries; row++) {
							await clear();
							// The browser opens its login dropdown when the field gains focus,
							// so a field the page focused itself is left first. Focused as by
							// Tab, not clicked: a humanized click's pointer events close the
							// dropdown its focus opened.
							await target.blur();
							await target.focus();
							// The dropdown opens once the browser has looked the logins up. An
							// ArrowDown before that only opens it, and the Enter after it would
							// submit the form instead of picking a login.
							await session.page.waitForTimeout(DROPDOWN_OPENS_MS);
							for (let down = 0; down < row; down++) {
								await keyboard.press("ArrowDown");
								// The dropdown is the browser's, outside the page: nothing in it
								// says the selection has moved.
								await session.page.waitForTimeout(DROPDOWN_KEY_MS);
							}
							await keyboard.press("Enter");
							if (!(await filledPassword(session, frame))) {
								throw new Error(
									`The browser filled no password from its ${count} saved login(s) for ${origin}. hand_off lets the person sign in.`,
								);
							}
							// Each login tried, the ones cleared again included: the page
							// may have echoed it while it was there.
							await notePasswords(session);
							const username = isPassword
								? undefined
								: await target.inputValue();
							if (
								args.username === undefined ||
								username?.toLowerCase() === args.username.toLowerCase()
							) {
								return answer({
									filled: args.ref,
									...(username === undefined ? {} : { username }),
									saved_logins: count,
								});
							}
						}
						// Not left filled in as a login the agent did not ask for.
						await clear();
						throw new Error(
							`None of the ${count} saved logins for ${origin} is ${args.username}.`,
						);
					});
				},
			),
		);
	}

	if (vault) {
		server.registerTool(
			"fill_vault_login",
			{
				title: "Fill a login from the password manager",
				description:
					`Sign in with a login from the person's ${vault.title}, matched to the site of the ` +
					"field's frame: the server types it in, and the password and one-time code never " +
					"reach you. `ref` is the username field: the password goes into the frame's " +
					"password field too when the page shows one, and otherwise into `field: " +
					'"password"` on the next step. A password field\'s ref types the password, and ' +
					'`field: "otp"` types the current one-time code into `ref`. `username` picks one ' +
					"of several logins for the site; with several and none picked, the result lists " +
					"them. `submit` presses Enter after the last field.",
				inputSchema: {
					session_id: sessionId,
					ref,
					username: z.string().optional(),
					field: z.enum(["username", "password", "otp"]).optional(),
					submit: z.boolean().optional(),
				},
				annotations: {
					title: "Fill a password manager login",
					openWorldHint: true,
				},
			},
			onSession(
				async (
					session,
					args: {
						session_id: string;
						ref: string;
						username?: string | undefined;
						field?: "username" | "password" | "otp" | undefined;
						submit?: boolean | undefined;
					},
				) => {
					const target = await locate(session, args.ref);
					const handle = await target.elementHandle();
					const frame = await handle.ownerFrame();
					await handle.dispose();
					if (!frame) throw new Error(`${args.ref} is no longer in the page.`);
					// Matched to the frame the keys go to, as type_secret is: a login
					// form in a third-party iframe gets that site's logins, not the page's.
					const url = frame.url();
					const site = new URL(url).origin;
					const here = (await vault.logins()).filter((login) =>
						login.urls.some((saved) => loginMatches(saved, url)),
					);
					if (!here.length) {
						throw new Error(
							`${vault.title} has no login for ${site}. hand_off lets the person sign in.`,
						);
					}
					const named =
						args.username === undefined
							? here
							: here.filter(
									(login) =>
										login.username.toLowerCase() ===
										(args.username as string).toLowerCase(),
								);
					const usernames = here.map((login) => login.username);
					if (!named.length) {
						throw new Error(
							`None of the ${vault.title} logins for ${site} is ${args.username}: ${usernames.join(", ")}.`,
						);
					}
					// Never a guess between accounts: the wrong one could lock the right one out.
					if (named.length > 1) {
						throw new Error(
							`${vault.title} has ${named.length} logins for ${site}; pick one by username: ${usernames.join(", ")}.`,
						);
					}
					const login = await vault.credentials(named[0].id);
					// Noted before anything is typed, so a page that echoes a key as it
					// arrives (a title, a URL, an error) has it hidden from the first result.
					session.passwords.add(login.password);
					if (login.otp) session.passwords.add(login.otp);

					const isPassword = (await target.getAttribute("type")) === "password";
					const field = args.field ?? (isPassword ? "password" : "username");
					// The manager may have waited for the person to unlock it, and a
					// username typed can move the page on: never into another site.
					const into = async (input: Locator, value: string) => {
						const now = frame.url();
						if (!named[0].urls.some((saved) => loginMatches(saved, now))) {
							throw new Error(
								`The page left ${site} before the login was filled in.`,
							);
						}
						await click(session, input);
						if (await input.inputValue()) await input.fill("");
						await input.pressSequentially(value);
					};
					const filled: Record<string, unknown> = {
						filled: args.ref,
						username: login.username,
					};
					// Its pixels are withheld throughout: half a password matches no check.
					await settled(session.page, () =>
						entering(session, async () => {
							let last: Locator = target;
							if (field === "otp") {
								if (!login.otp) {
									throw new Error(
										`That ${vault.title} login has no one-time code.`,
									);
								}
								await into(target, login.otp);
								filled.otp = "typed";
							} else if (field === "password") {
								await into(target, login.password);
								filled.password = "typed";
							} else {
								await into(target, login.username);
								let password: Locator | undefined;
								for (const candidate of await frame
									.locator("input[type=password]")
									.all()) {
									if (await candidate.isVisible()) {
										password = candidate;
										break;
									}
								}
								if (password) {
									await into(password, login.password);
									last = password;
									filled.password = "typed";
								} else {
									// A sign-in that asks for the password on its next page.
									filled.password =
										'not on this page: fill_vault_login with field "password" on the next step';
								}
							}
							if (args.submit) await last.press("Enter");
						}),
					);
					return answer(filled);
				},
			),
		);
	}

	/** Whether a password field in `frame` fills within a few seconds. */
	async function filledPassword(
		session: Session,
		frame: Frame,
	): Promise<boolean> {
		for (let waited = 0; waited < 5000; waited += 100) {
			if ((await passwordsIn(frame)).length) return true;
			await session.page.waitForTimeout(100);
		}
		return false;
	}

	server.registerTool(
		"select_option",
		{
			title: "Select an option",
			description:
				"Choose options in a <select> by ref, by their label or value. Several for a multiple select.",
			inputSchema: {
				session_id: sessionId,
				ref,
				options: z.array(z.string()).min(1),
			},
			annotations: { title: "Select an option", openWorldHint: true },
		},
		onSession(
			async (
				session,
				args: { session_id: string; ref: string; options: string[] },
			) => {
				const target = await locate(session, args.ref);
				const selected = await settled(session.page, () =>
					target.selectOption(args.options),
				);
				return answer({ selected });
			},
		),
	);

	server.registerTool(
		"press_key",
		{
			title: "Press a key",
			description:
				"Press a key or chord on the focused element, such as Enter, Escape, ArrowDown, Tab or Control+a.",
			inputSchema: { session_id: sessionId, key: z.string() },
			annotations: { title: "Press a key", openWorldHint: true },
		},
		onSession(async (session, args: { session_id: string; key: string }) => {
			const { page } = session;
			await settled(page, () =>
				pressing(session, () => page.keyboard.press(args.key)),
			);
			return answer({ pressed: args.key, ...whereNow(session, page) });
		}),
	);

	server.registerTool(
		"go_back",
		{
			title: "Go back",
			description: "Go back one page in the tab's history.",
			inputSchema: { session_id: sessionId },
			annotations: { title: "Go back", openWorldHint: true },
		},
		onSession(async (session) => {
			await session.page.goBack();
			return answer({
				url: session.page.url(),
				title: await session.page.title(),
			});
		}),
	);

	server.registerTool(
		"tabs",
		{
			title: "List tabs",
			description:
				"The session's open tabs, by index, and which one the tools act on.",
			inputSchema: { session_id: sessionId },
			annotations: { title: "List tabs", readOnlyHint: true },
		},
		onSession(async (session) =>
			answer({
				tabs: await Promise.all(
					session.pages.map(async (page, index) => ({
						index,
						url: page.url(),
						title: await page.title(),
						current: page === session.page,
					})),
				),
			}),
		),
	);

	server.registerTool(
		"switch_tab",
		{
			title: "Switch tab",
			description:
				"Act on another tab, by its index from tabs; `close` closes the current one first.",
			inputSchema: {
				session_id: sessionId,
				index: z.number().int().min(0),
				close: z.boolean().optional(),
			},
			annotations: { title: "Switch tab" },
		},
		onSession(
			async (
				session,
				args: {
					session_id: string;
					index: number;
					close?: boolean | undefined;
				},
			) => {
				const target = session.pages[args.index];
				if (!target) {
					throw new Error(
						`There is no tab ${args.index}; the session has ${session.pages.length}.`,
					);
				}
				if (args.close && target !== session.page) await session.page.close();
				session.page = target;
				if (session.visible) await target.bringToFront();
				return answer({ url: target.url(), title: await target.title() });
			},
		),
	);

	server.registerTool(
		"scroll",
		{
			title: "Scroll",
			description:
				"Scroll an element into view by ref; with `delta_y`, then wheel that many pixels " +
				"from it (positive is down).",
			inputSchema: {
				session_id: sessionId,
				ref,
				delta_y: z.number().optional(),
			},
			annotations: { title: "Scroll", openWorldHint: true },
		},
		onSession(
			async (
				session,
				args: { session_id: string; ref: string; delta_y?: number | undefined },
			) => {
				const target = await locate(session, args.ref);
				await target.scrollIntoViewIfNeeded();
				if (args.delta_y !== undefined) {
					await target.hover();
					await session.page.mouse.wheel(0, args.delta_y);
				}
				return answer({ scrolled: args.ref });
			},
		),
	);

	server.registerTool(
		"hover",
		{
			title: "Hover",
			description: "Move the pointer over an element by ref.",
			inputSchema: { session_id: sessionId, ref },
			annotations: { title: "Hover", openWorldHint: true },
		},
		onSession(async (session, args: { session_id: string; ref: string }) => {
			await (await locate(session, args.ref)).hover();
			return answer({ hovered: args.ref });
		}),
	);

	server.registerTool(
		"screenshot",
		{
			title: "Screenshot",
			description:
				"A PNG of the viewport. Use snapshot unless the pixels themselves matter.",
			inputSchema: { session_id: sessionId },
			annotations: {
				title: "Screenshot",
				readOnlyHint: true,
				openWorldHint: true,
			},
		},
		onSession(async (session) => {
			const shot = await pixels(session, session.page, { type: "png" });
			if (!shot) {
				throw new Error(
					"The page navigated while it was captured. Take the screenshot again.",
				);
			}
			if ("hidden" in shot) {
				throw new Error(
					`${shot.hidden} snapshot shows the page as text, without it.`,
				);
			}
			return answer({ url: session.page.url() }, [
				{
					type: "image",
					data: shot.image.toString("base64"),
					mimeType: "image/png",
				},
			]);
		}),
	);

	if (uploads) {
		server.registerTool(
			"upload_file",
			{
				title: "Upload files",
				description:
					"Attach files from the uploads directory, by name, to a file input by ref, or to " +
					"the button or field that opens the page's file picker. Several for a multiple input.",
				inputSchema: {
					session_id: sessionId,
					ref,
					files: z
						.array(z.string())
						.min(1)
						.describe("Names inside the uploads directory."),
				},
				annotations: { title: "Upload files", openWorldHint: true },
			},
			onSession(
				async (
					session,
					args: { session_id: string; ref: string; files: string[] },
				) => {
					const paths = args.files.map((name) => uploadable(uploads, name));
					const target = await locate(session, args.ref);
					const isInput = await target.evaluate(
						(element) =>
							element instanceof HTMLInputElement && element.type === "file",
					);
					if (isInput) {
						await target.setInputFiles(paths);
					} else {
						// Listening takes the picker over, so no dialog opens.
						const [chooser] = await Promise.all([
							session.page.waitForEvent("filechooser", { timeout: 10_000 }),
							click(session, target),
						]);
						await chooser.setFiles(paths);
					}
					return answer({ uploaded: args.files, ref: args.ref });
				},
			),
		);
	}

	server.registerTool(
		"hand_off",
		{
			title: "Hand the window to the person",
			description:
				"Bring a visible session's window to the front for the person to act in: a secret " +
				"that is not configured, a payment, a captcha. Then stop, tell them `reason`, and wait until " +
				"they say they are done; snapshot again before acting, since the page has changed.",
			inputSchema: {
				session_id: sessionId,
				reason: z.string().describe("What the person needs to do."),
			},
			annotations: { title: "Hand the window to the person" },
		},
		onSession(async (session, args: { session_id: string; reason: string }) => {
			if (!session.visible) {
				throw new Error(
					"This session has no window. session_open with visible: true opens one a person can use.",
				);
			}
			await session.page.bringToFront();
			return answer({ handed_off: true, reason: args.reason });
		}),
	);

	server.registerTool(
		"session_close",
		{
			title: "Close a browser session",
			description: "Close the browser.",
			inputSchema: { session_id: sessionId },
			annotations: {
				title: "Close a browser session",
				destructiveHint: true,
				openWorldHint: true,
			},
		},
		onSession(async (session) => {
			sessions.delete(session.id);
			await session.close();
			return answer({ closed: true });
		}),
	);

	return {
		server,
		closeAll: async () => {
			await Promise.allSettled(
				[...sessions.values()].map((session) => session.close()),
			);
			// A live view that failed to start has nothing to close.
			await viewing?.then(
				(view) => view.close(),
				() => {},
			);
		},
	};
}
