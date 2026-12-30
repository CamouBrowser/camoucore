/** The tools over the protocol, in process, against a launcher with no browser. */
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import type { Browser, BrowserType } from "playwright-core";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { Secrets } from "../../src/mcp/secrets.js";
import {
	createServer,
	type Launcher,
	type ServerOptions,
} from "../../src/mcp/server.js";
import type { Credentials, Vault, VaultLogin } from "../../src/mcp/vaults.js";
import { events, type LiveEvent } from "./events.js";
// Plain JavaScript, so the spawned server in cli.test.ts can import it too.
import * as fake from "./fake-launcher.mjs";

const calls: any[] = fake.calls;
const firefox = { name: () => "firefox" } as unknown as BrowserType;

interface Connected {
	tool(
		name: string,
		args?: Record<string, unknown>,
	): Promise<{ json: any; text: string; raw: any; isError: boolean }>;
	toolNames(): Promise<string[]>;
	launched: (Browser & { crash(): void })[];
}

let client: Client | undefined;
let closeAll: (() => Promise<void>) | undefined;

async function connect(
	overrides: Partial<Launcher> = {},
	options: ServerOptions = {},
): Promise<Connected> {
	const launched: Connected["launched"] = [];
	const launcher: Launcher = {
		PRODUCT: fake.PRODUCT,
		NewBrowser: async (browserType, options) => {
			const browser = await fake.NewBrowser(browserType, options);
			launched.push(browser);
			return browser;
		},
		...overrides,
	};
	const created = createServer(launcher, firefox, options);
	const { server } = created;
	closeAll = created.closeAll;
	const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
	await server.connect(serverSide);
	client = new Client({ name: "test", version: "1.0.0" });
	await client.connect(clientSide);
	const connected = client;
	return {
		launched,
		async toolNames() {
			const { tools } = await connected.listTools();
			return tools.map((tool) => tool.name).sort();
		},
		async tool(name, args = {}) {
			const raw: any = await connected.callTool({ name, arguments: args });
			const text: string = raw.content.find(
				(part: any) => part.type === "text",
			)?.text;
			// The SDK words a schema refusal itself, as text.
			const json = text.startsWith("{") ? JSON.parse(text) : null;
			return { raw, json, text, isError: Boolean(raw.isError) };
		},
	};
}

async function open(
	mcp: Connected,
	args: Record<string, unknown> = {},
): Promise<string> {
	const opened = await mcp.tool("session_open", args);
	expect(opened.isError, JSON.stringify(opened.json)).toBe(false);
	return opened.json.session_id;
}

const pageCalls = (action: string) => calls.filter((c) => c.action === action);

/** The live view's first event for a session that has not navigated: the page it shows. */
const BLANK = { event: "url", data: "about:blank" };

describe("camoucore-mcp tools", () => {
	beforeEach(() => {
		calls.length = 0;
		fake.page.tree = '- button "Go" [ref=e2]';
		fake.page.fileInput = true;
		fake.page.navigatesDuringSnapshot = undefined;
		fake.page.slowNavigation = false;
		fake.page.title = "A page";
		fake.page.login = undefined;
		fake.page.clickNavigates = undefined;
		fake.page.pressCloses = undefined;
		fake.page.childFrames = [];
		fake.page.text = "Go";
		fake.page.fields = [];
		fake.page.image = Buffer.from("not really a png");
		fake.page.duringScreenshot = undefined;
		fake.page.duringRead = undefined;
		fake.page.textDelay = 0;
		fake.page.unannounced = undefined;
		fake.page.cursor = undefined;
		fake.page.keyMs = 0;
		fake.page.unmasks = false;
		fake.page.unmasked = false;
		fake.page.placeholder = "Your name";
		fake.page.alt = "A cat";
		fake.page.restored = ["about:blank"];
	});
	afterEach(async () => {
		await client?.close();
		await closeAll?.();
	});

	it("offers type_secret only with secrets", async () => {
		const base = [
			"click",
			"click_at",
			"go_back",
			"hand_off",
			"hover",
			"navigate",
			"press_key",
			"screenshot",
			"scroll",
			"select_option",
			"session_close",
			"session_open",
			"snapshot",
			"switch_tab",
			"tabs",
			"type",
		];
		expect(await (await connect()).toolNames()).toEqual(base);
		await client?.close();
		const withSecrets = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		expect(await withSecrets.toolNames()).toEqual(
			[...base, "type_secret"].sort(),
		);
	});

	it("launches headless and humanized unless asked otherwise", async () => {
		const mcp = await connect();
		await open(mcp);
		await open(mcp, { os: "windows", visible: true, humanize: false });
		expect(pageCalls("launch")).toEqual([
			{
				action: "launch",
				engine: "firefox",
				options: { headless: true, humanize: true },
			},
			{
				action: "launch",
				engine: "firefox",
				options: { headless: false, humanize: false, os: "windows" },
			},
		]);
	});

	it("acts on the page by aria ref", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		const navigated = await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/",
		});
		expect(navigated.json).toEqual({
			url: "https://example.com/",
			title: "A page",
			status: 200,
		});
		const snap = await mcp.tool("snapshot", { session_id });
		expect(snap.json.snapshot).toContain("[ref=e2]");
		expect(pageCalls("ariaSnapshot")[0].options).toEqual({ mode: "ai" });

		await mcp.tool("click", { session_id, ref: "e2" });
		await mcp.tool("hover", { session_id, ref: "e3" });
		await mcp.tool("type", { session_id, ref: "e4", text: "hi", submit: true });
		await mcp.tool("scroll", { session_id, ref: "e5", delta_y: 300 });
		expect(
			calls
				.filter((c) => c.selector)
				.map((c) => [c.action, c.selector, c.argument]),
		).toEqual([
			["click", "aria-ref=e2", undefined],
			["hover", "aria-ref=e3", undefined],
			["click", "aria-ref=e4", undefined],
			["pressSequentially", "aria-ref=e4", "hi"],
			["press", "aria-ref=e4", "Enter"],
			["scrollIntoViewIfNeeded", "aria-ref=e5", undefined],
			["hover", "aria-ref=e5", undefined],
		]);
		expect(pageCalls("wheel")).toEqual([{ action: "wheel", x: 0, y: 300 }]);

		const shot = await mcp.tool("screenshot", { session_id });
		expect(shot.raw.content[1]).toMatchObject({
			type: "image",
			mimeType: "image/png",
		});
	});

	it("selects, presses keys and goes back", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		const selected = await mcp.tool("select_option", {
			session_id,
			ref: "e7",
			options: ["Blue"],
		});
		expect(selected.json).toEqual({ selected: ["Blue"] });
		await mcp.tool("press_key", { session_id, key: "Escape" });
		await mcp.tool("go_back", { session_id });
		expect(
			calls
				.filter((c) => ["selectOption", "key", "goBack"].includes(c.action))
				.map((c) => [c.action, c.selector ?? c.key]),
		).toEqual([
			["selectOption", "aria-ref=e7"],
			["key", "Escape"],
			["goBack", undefined],
		]);
	});

	it("answers an action with the page its navigation led to", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		// Begun a moment after the click returns, as a link's navigation is, and
		// committed well after the half second the server waits for one to
		// begin, as when its request waits on a slow proxy lookup.
		fake.page.clickNavigates = { to: "https://example.com/next", after: 1500 };
		expect((await mcp.tool("click", { session_id, ref: "e2" })).json).toEqual({
			clicked: "e2",
			url: "https://example.com/next",
		});
		fake.page.clickNavigates = { to: "https://example.com/last", after: 1500 };
		expect(
			(await mcp.tool("click_at", { session_id, x: 58, y: 270 })).json,
		).toEqual({ clicked: { x: 58, y: 270 }, url: "https://example.com/last" });
		expect(pageCalls("waitForLoadState")).toEqual([
			{ action: "waitForLoadState", state: "load" },
			{ action: "waitForLoadState", state: "load" },
		]);
	});

	it("waits for no navigation that gets no response", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		fake.page.clickNavigates = { to: "https://example.com/next", fails: true };
		expect((await mcp.tool("click", { session_id, ref: "e2" })).json).toEqual({
			clicked: "e2",
			url: "https://example.com/",
		});
		expect(pageCalls("waitForLoadState")).toEqual([]);
	});

	it("lists the page's frames with their boxes, for what no ref reaches", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		const session_id = await open(mcp);
		fake.page.childFrames = [
			{
				url: "https://challenges.example/widget?k=hunter22",
				box: { x: 28.8, y: 238.35, width: 299.99, height: 65 },
			},
			// Not laid out, or detached: nothing to aim at.
			{ url: "https://ads.example/", box: null },
			{
				url: "https://hidden.example/",
				box: { x: 0, y: 0, width: 0, height: 0 },
			},
		];
		const whole = await mcp.tool("snapshot", { session_id });
		expect(whole.json.frames).toEqual([
			{
				url: "https://challenges.example/widget?k=<secret:password>",
				box: { x: 29, y: 238, width: 300, height: 65 },
			},
		]);
		// One element's subtree is not the page: its frames are not listed.
		const part = await mcp.tool("snapshot", { session_id, ref: "e2" });
		expect(part.json).not.toHaveProperty("frames");
		fake.page.childFrames = [];
		expect(
			(await mcp.tool("snapshot", { session_id })).json,
		).not.toHaveProperty("frames");
	});

	it("finds a secret drawn in any of the page's frames", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		const session_id = await open(mcp);
		fake.page.childFrames = [
			{
				url: "https://pay.example/",
				box: { x: 0, y: 0, width: 300, height: 65 },
				text: "Your code is hunter22",
			},
		];
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("holds a secret");
	});

	it("clicks a point of the viewport, for what has no ref", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		expect(
			(await mcp.tool("click_at", { session_id, x: 58, y: 270 })).json,
		).toEqual({
			clicked: { x: 58, y: 270 },
			url: "https://example.com/",
		});
		expect(pageCalls("mouseClick")).toEqual([
			{ action: "mouseClick", x: 58, y: 270 },
		]);
		expect(
			(await mcp.tool("click_at", { session_id, x: -1, y: 10 })).isError,
		).toBe(true);
		// A frame below the fold is listed with a box outside the viewport.
		const below = await mcp.tool("click_at", { session_id, x: 58, y: 900 });
		expect(below.json.message).toContain("outside the 1280x720 viewport");
		expect(pageCalls("mouseClick")).toHaveLength(1);
	});

	it("reads only the part of the page asked for", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		fake.page.tree = [
			"- main [ref=e1]:",
			"  - generic [ref=e2]:",
			'    - heading "Identity validations" [level=2] [ref=e3]',
			'    - grid "Identity validations" [ref=e4]:',
			"      - row [ref=e5]:",
			'        - gridcell "CamoufoxCloud LLC" [ref=e6]',
			'        - gridcell "Action Required" [ref=e7]',
			'  - button "Refresh" [ref=e8]',
		].join("\n");

		const found = await mcp.tool("snapshot", {
			session_id,
			find: "action required",
		});
		// The match, under its named ancestors; the bare container is left out.
		expect(found.json.snapshot).toBe(
			[
				"- main [ref=e1]:",
				'    - grid "Identity validations" [ref=e4]:',
				"      - row [ref=e5]:",
				'        - gridcell "Action Required" [ref=e7]',
			].join("\n"),
		);
		const missing = await mcp.tool("snapshot", {
			session_id,
			find: "Completed",
		});
		expect(missing.json.snapshot).toBe('Nothing here contains "Completed".');

		await mcp.tool("snapshot", { session_id, ref: "e4", depth: 2 });
		expect(pageCalls("ariaSnapshot").at(-1)).toEqual({
			action: "ariaSnapshot",
			selector: "aria-ref=e4",
			options: { mode: "ai", depth: 2 },
		});
	});

	it("searches a snapshot only after its secrets are redacted", async () => {
		const secrets = new Secrets({ "example.com": { password: "hunter22" } });
		const mcp = await connect({}, { secrets });
		const session_id = await open(mcp);
		fake.page.tree = '- textbox "Password" [ref=e2]: hunter22';
		const probe = await mcp.tool("snapshot", { session_id, find: "hunter2" });
		expect(probe.json.snapshot).toBe('Nothing here contains "hunter2".');
		const named = await mcp.tool("snapshot", { session_id, find: "secret" });
		expect(named.json.snapshot).toBe(
			'- textbox "Password" [ref=e2]: <secret:password>',
		);
	});

	it("uploads only files inside the uploads directory", async () => {
		expect(await (await connect()).toolNames()).not.toContain("upload_file");
		await client?.close();

		const base = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-test-"));
		const uploads = path.join(base, "uploads");
		fs.mkdirSync(uploads);
		fs.writeFileSync(path.join(uploads, "letter.pdf"), "%PDF");
		fs.mkdirSync(path.join(uploads, "folder"));
		fs.writeFileSync(path.join(base, "private.txt"), "not for pages");
		fs.symlinkSync(
			path.join(base, "private.txt"),
			path.join(uploads, "link.txt"),
		);
		try {
			const mcp = await connect({}, { uploads });
			expect(client?.getInstructions()).toContain(uploads);
			const session_id = await open(mcp);

			const uploaded = await mcp.tool("upload_file", {
				session_id,
				ref: "e9",
				files: ["letter.pdf"],
			});
			expect(uploaded.json).toEqual({ uploaded: ["letter.pdf"], ref: "e9" });
			const letter = fs.realpathSync(path.join(uploads, "letter.pdf"));
			expect(pageCalls("setInputFiles")).toEqual([
				{
					action: "setInputFiles",
					selector: "aria-ref=e9",
					argument: [letter],
				},
			]);

			// A button that opens the picker: the picker is answered instead.
			fake.page.fileInput = false;
			await mcp.tool("upload_file", {
				session_id,
				ref: "e10",
				files: ["letter.pdf"],
			});
			expect(pageCalls("click").at(-1).selector).toBe("aria-ref=e10");
			expect(pageCalls("chooserSetFiles")).toEqual([
				{ action: "chooserSetFiles", event: "filechooser", files: [letter] },
			]);

			for (const [name, message] of [
				["../private.txt", "outside the uploads directory"],
				// Whether a file exists out there is not the agent's to learn.
				["../no-such-file", "outside the uploads directory"],
				[path.join(base, "private.txt"), "outside the uploads directory"],
				["link.txt", "outside the uploads directory"],
				["folder", "not a file"],
				["missing.pdf", "There is no missing.pdf"],
			]) {
				const refused = await mcp.tool("upload_file", {
					session_id,
					ref: "e9",
					files: [name],
				});
				expect(refused.isError, name).toBe(true);
				expect(refused.json.message).toContain(message);
			}
			expect(pageCalls("setInputFiles")).toHaveLength(1);
		} finally {
			fs.rmSync(base, { recursive: true, force: true });
		}
	});

	it("tells the agent its secrets by name and never sends a placeholder as text", async () => {
		const secrets = new Secrets({ "example.com": { password: "hunter22" } });
		const mcp = await connect({}, { secrets });
		const instructions = client?.getInstructions() ?? "";
		expect(instructions).toContain('{"example.com":["password"]}');
		expect(instructions).not.toContain("hunter22");

		const session_id = await open(mcp);
		const refused = await mcp.tool("type", {
			session_id,
			ref: "e4",
			text: "<secret:password>",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain("type_secret");
		expect(pageCalls("pressSequentially")).toEqual([]);
	});

	it("says a tool failed because the page left the allowed domains", async () => {
		// A click's navigation can commit while the next tool reads the page; the
		// frames detaching under it is a symptom, the domain is what to report.
		const mcp = await connect({}, { allowedDomains: ["*.example.com"] });
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://www.example.com/" });
		fake.page.navigatesDuringSnapshot = "https://example.org/";
		const refused = await mcp.tool("snapshot", { session_id });
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain("outside the allowed domains");
		expect(refused.json.message).not.toContain("detached");
		expect(pageCalls("goto").at(-1).url).toBe("about:blank");
	});

	it("sends a page that left the allowed domains back once, however the news arrives", async () => {
		// The tool can see the new URL before framenavigated reaches the guard:
		// both sending the page back made one goto interrupt the other.
		const mcp = await connect({}, { allowedDomains: ["*.example.com"] });
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://www.example.com/" });
		fake.page.slowNavigation = true;
		fake.page.navigatesDuringSnapshot = "https://example.org/";
		const refused = await mcp.tool("snapshot", { session_id });
		expect(refused.json.message).toContain("outside the allowed domains");
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect((await mcp.tool("snapshot", { session_id })).json.url).toBe(
			"about:blank",
		);
	});

	it("navigates only inside the allowed domains", async () => {
		const mcp = await connect({}, { allowedDomains: ["*.example.com"] });
		const session_id = await open(mcp);
		const refused = await mcp.tool("navigate", {
			session_id,
			url: "https://example.org/",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain("outside the allowed domains");
		expect(
			(
				await mcp.tool("navigate", {
					session_id,
					url: "https://www.example.com/",
				})
			).isError,
		).toBe(false);
		expect(pageCalls("goto").map((c) => c.url)).toEqual([
			"https://www.example.com/",
		]);
	});

	it("navigates to web pages only", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		for (const url of ["file:///etc/passwd", "about:config", "data:,x"]) {
			const refused = await mcp.tool("navigate", { session_id, url });
			expect(refused.isError).toBe(true);
			expect(refused.text).toContain("navigate takes an http or https URL");
		}
		expect(pageCalls("goto")).toEqual([]);
	});

	it("refuses an unknown session and a failed action without dropping the session", async () => {
		const mcp = await connect();
		const unknown = await mcp.tool("snapshot", { session_id: "nope" });
		expect(unknown.isError).toBe(true);
		expect(unknown.json.message).toContain("No open session nope");

		const session_id = await open(mcp);
		const stale = await mcp.tool("click", { session_id, ref: "gone" });
		expect(stale.isError).toBe(true);
		expect(stale.json.message).toContain("stale ref");
		const missing = await mcp.tool("click", { session_id, ref: "missing" });
		expect(missing.isError).toBe(true);
		expect(missing.json.message).toBe(
			"Ref missing is not on the page: it changed since the snapshot. Take a new snapshot.",
		);
		expect(pageCalls("click")).toEqual([]);
		expect((await mcp.tool("snapshot", { session_id })).isError).toBe(false);
	});

	it("refuses a launch that fails", async () => {
		const mcp = await connect({
			NewBrowser: async () => {
				throw new Error("The launch failed");
			},
		});
		const refused = await mcp.tool("session_open");
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toBe("The launch failed");
	});

	it("hands off only a session with a window", async () => {
		const mcp = await connect();
		const headless = await open(mcp);
		const refused = await mcp.tool("hand_off", {
			session_id: headless,
			reason: "Log in",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain("visible: true");

		const visible = await open(mcp, { visible: true });
		const handed = await mcp.tool("hand_off", {
			session_id: visible,
			reason: "Log in",
		});
		expect(handed.json).toEqual({ handed_off: true, reason: "Log in" });
		expect(pageCalls("bringToFront")).toHaveLength(1);
	});

	it("forgets a session that was closed or whose browser went away", async () => {
		const mcp = await connect();
		const closed = await open(mcp);
		expect(
			(await mcp.tool("session_close", { session_id: closed })).json,
		).toEqual({
			closed: true,
		});
		expect(pageCalls("close")).toHaveLength(1);
		expect((await mcp.tool("snapshot", { session_id: closed })).isError).toBe(
			true,
		);

		const crashed = await open(mcp);
		mcp.launched[1].crash();
		expect((await mcp.tool("snapshot", { session_id: crashed })).isError).toBe(
			true,
		);
	});

	it("launches passthrough only on a launcher that takes it, and with no os", async () => {
		const refused = await connect();
		const old = await refused.tool("session_open", { passthrough: true });
		expect(old.isError).toBe(true);
		expect(old.json.message).toContain("does not take passthrough");
		expect(pageCalls("launch")).toEqual([]);
		await client?.close();

		const mcp = await connect({ PASSTHROUGH: true });
		const withOs = await mcp.tool("session_open", {
			passthrough: true,
			os: "windows",
		});
		expect(withOs.isError).toBe(true);
		expect(withOs.json.message).toContain("takes no `os`");
		await open(mcp, { passthrough: true });
		expect(pageCalls("launch")[0].options).toEqual({
			headless: true,
			humanize: true,
			passthrough: true,
		});
	});

	/** A Firefox profile as a running browser leaves it: locked, with a cache. */
	function makeProfile(): string {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-test-"));
		fs.writeFileSync(path.join(dir, "prefs.js"), "// prefs\n");
		fs.writeFileSync(path.join(dir, "cookies.sqlite"), "cookies");
		fs.writeFileSync(path.join(dir, "lock"), "");
		fs.writeFileSync(path.join(dir, ".parentlock"), "");
		fs.mkdirSync(path.join(dir, "cache2"));
		fs.writeFileSync(path.join(dir, "cache2", "entry"), "cached");
		return dir;
	}

	it("offers profile only when one is configured", async () => {
		// session_open's arguments, on the client connected last.
		const schemaOf = async () => {
			const { tools } = await (client as Client).listTools();
			return Object.keys(
				tools.find((tool) => tool.name === "session_open")?.inputSchema
					.properties ?? {},
			);
		};
		const without = await connect();
		expect(await schemaOf()).not.toContain("profile");
		// An unknown argument is dropped by the schema, so nothing runs on a profile.
		await open(without, { profile: true });
		expect(pageCalls("launch")[0].options.user_data_dir).toBeUndefined();
		await client?.close();

		const withProfile = await connect({}, { profile: makeProfile() });
		expect(await schemaOf()).toContain("profile");
		// Without a profile the tool list is the base one ("offers type_secret only with secrets").
		expect(await withProfile.toolNames()).toContain("fill_saved_login");
	});

	it("runs a session on a private copy of the profile, removed at close", async () => {
		const profile = makeProfile();
		const mcp = await connect({}, { profile });
		const session_id = await open(mcp, { profile: true, visible: true });
		const { options } = pageCalls("launch")[0];
		expect(options.persistent_context).toBe(true);
		const copy: string = options.user_data_dir;
		expect(copy).not.toBe(profile);
		expect(fs.statSync(copy).mode & 0o077).toBe(0);
		expect(fs.readdirSync(copy).sort()).toEqual([
			"cookies.sqlite",
			"prefs.js",
			"user.js",
		]);
		// The persistent context's own tab is the one the tools act on.
		expect((await mcp.tool("snapshot", { session_id })).isError).toBe(false);

		await mcp.tool("session_close", { session_id });
		expect(fs.existsSync(copy)).toBe(false);
		expect(fs.readdirSync(profile).sort()).toEqual([
			".parentlock",
			"cache2",
			"cookies.sqlite",
			"lock",
			"prefs.js",
		]);
	});

	it("lists every tab a profile session opened with, and acts on any of them", async () => {
		fake.page.restored = ["https://a.example/", "https://b.example/"];
		const mcp = await connect({}, { profile: makeProfile() });
		const session_id = await open(mcp, { profile: true });
		const { tabs } = (await mcp.tool("tabs", { session_id })).json;
		expect(tabs.map((tab: any) => [tab.index, tab.url, tab.current])).toEqual([
			[0, "https://a.example/", true],
			[1, "https://b.example/", false],
		]);
		await mcp.tool("switch_tab", { session_id, index: 1 });
		expect((await mcp.tool("snapshot", { session_id })).json).toMatchObject({
			url: "https://b.example/",
			tabs: 2,
		});
	});

	it.each([
		["click", { ref: "e2" }, "during"],
		["click", { ref: "e2" }, "after"],
		["click_at", { x: 5, y: 5 }, "during"],
		["press_key", { key: "Enter" }, "during"],
	])("%s %j that closes its own tab %s it is a success on the tab left", async (tool, args, when) => {
		fake.page.restored = ["https://a.example/", "https://b.example/"];
		const mcp = await connect({}, { profile: makeProfile() });
		const session_id = await open(mcp, { profile: true });
		await mcp.tool("switch_tab", { session_id, index: 1 });
		fake.page.pressCloses = when;
		const { json, isError } = await mcp.tool(tool, { session_id, ...args });
		expect(isError).toBe(false);
		expect(json).toMatchObject({
			url: "https://a.example/",
			tab_closed: "This closed its tab. The tools now act on tab 0.",
		});
		const { tabs } = (await mcp.tool("tabs", { session_id })).json;
		expect(tabs.map((tab: any) => tab.url)).toEqual(["https://a.example/"]);
	});

	it("a click that closes the only tab is refused, and so is one that fails in an open tab", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		const lost = await mcp.tool("click", { session_id, ref: "gone" });
		expect(lost.isError).toBe(true);
		fake.page.pressCloses = "during";
		const last = await mcp.tool("click", { session_id, ref: "e2" });
		expect(last.isError).toBe(true);
	});

	it("shows no tab a profile opened outside the allowed domains", async () => {
		fake.page.restored = [
			"https://other.test/",
			"https://www.example.com/",
			"https://mail.test/",
		];
		const mcp = await connect(
			{},
			{ profile: makeProfile(), allowedDomains: ["*.example.com"] },
		);
		const session_id = await open(mcp, { profile: true });
		const { tabs } = (await mcp.tool("tabs", { session_id })).json;
		expect(tabs.map((tab: any) => tab.url)).toEqual([
			"about:blank",
			"https://www.example.com/",
			"about:blank",
		]);
	});

	it("forces the prefs the browser needs to start over the profile's own", async () => {
		// Regression: a profile whose prefs.js turns dump() off hid the line
		// the browser prints when it is ready to be driven, so every launch on
		// it waited out Playwright's timeout. Firefox reads user.js after
		// prefs.js, and a profile's own user.js must survive, ahead of ours.
		const profile = makeProfile();
		fs.writeFileSync(
			path.join(profile, "prefs.js"),
			'user_pref("browser.dom.window.dump.enabled", false);\n',
		);
		fs.writeFileSync(path.join(profile, "user.js"), 'user_pref("a.b", 1);');
		const mcp = await connect({}, { profile });
		await open(mcp, { profile: true });
		const copy: string = pageCalls("launch")[0].options.user_data_dir;
		const lines = fs
			.readFileSync(path.join(copy, "user.js"), "utf8")
			.split("\n")
			.filter(Boolean);
		expect(lines[0]).toBe('user_pref("a.b", 1);');
		expect(lines.slice(1)).toContain(
			'user_pref("browser.dom.window.dump.enabled", true);',
		);
		// The password manager offers the saved logins, and fills one only when
		// fill_saved_login picks it from a dropdown of logins alone.
		expect(lines.slice(1)).toEqual(
			expect.arrayContaining([
				'user_pref("signon.rememberSignons", true);',
				'user_pref("signon.autofillForms", false);',
				'user_pref("signon.generation.enabled", false);',
				'user_pref("signon.firefoxRelay.feature", "disabled");',
				'user_pref("signon.showAutoCompleteImport", "");',
			]),
		);
		// The person's own profile is never written to.
		expect(fs.readFileSync(path.join(profile, "user.js"), "utf8")).toBe(
			'user_pref("a.b", 1);',
		);
	});

	it("runs the copy without the profile's extensions or site zoom", async () => {
		// Regression: a Firefox profile names each add-on by its absolute path,
		// so the copy ran the person's extensions from the original profile, and
		// a password manager's locked inline panel took the focus from the
		// browser's login dropdown: fill_saved_login filled nothing.
		const profile = makeProfile();
		fs.mkdirSync(path.join(profile, "extensions"));
		fs.writeFileSync(
			path.join(profile, "extensions", "manager@example.xpi"),
			"xpi",
		);
		// The sites' zoom, which made a session's clicks miss.
		fs.writeFileSync(path.join(profile, "content-prefs.sqlite"), "");
		for (const file of [
			"extensions.json",
			"addonStartup.json.lz4",
			"extension-preferences.json",
			"extension-settings.json",
		]) {
			fs.writeFileSync(path.join(profile, file), "{}");
		}
		const mcp = await connect({}, { profile });
		await open(mcp, { profile: true });
		const copy: string = pageCalls("launch")[0].options.user_data_dir;
		expect(fs.readdirSync(copy).sort()).toEqual([
			"cookies.sqlite",
			"prefs.js",
			"user.js",
		]);
		// The person's own profile keeps them.
		expect(
			fs.existsSync(path.join(profile, "extensions", "manager@example.xpi")),
		).toBe(true);
	});

	/** A profile with these logins saved, by origin; their secrets are encrypted. */
	function profileWithLogins(origins: string[]): string {
		const dir = makeProfile();
		fs.writeFileSync(
			path.join(dir, "logins.json"),
			JSON.stringify({
				logins: origins.map((hostname) => ({
					hostname,
					encryptedUsername: "MEIE...",
					encryptedPassword: "MEIE...",
				})),
			}),
		);
		return dir;
	}

	const SAVED = [
		{ username: "ada@example.com", password: "first-saved-password" },
		{ username: "bob@example.com", password: "second-saved-password" },
	];

	it("fills a saved login by username from the browser's dropdown, never showing it", async () => {
		const mcp = await connect(
			{},
			{
				profile: profileWithLogins([
					"https://example.com",
					"https://example.com",
					"https://elsewhere.example",
				]),
			},
		);
		const session_id = await open(mcp, { profile: true });
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/login",
		});
		fake.page.login = fake.loginForm(SAVED);
		calls.length = 0;

		const filled = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "user",
			username: "Bob@example.com",
		});
		expect(filled.isError, filled.text).toBe(false);
		// The first row is Ada's; the second, one more ArrowDown, is Bob's.
		expect(filled.json).toEqual({
			filled: "user",
			username: "bob@example.com",
			saved_logins: 2,
		});
		expect(pageCalls("key").map((c) => c.key)).toEqual([
			"ArrowDown",
			"Enter",
			"ArrowDown",
			"ArrowDown",
			"Enter",
		]);
		// The page had focused the field: it is left before the focus that
		// opens the dropdown, since only gaining focus opens it.
		expect(
			calls
				.filter((c) => c.selector === "aria-ref=user")
				.map((c) => c.action)
				.slice(0, 2),
		).toEqual(["blur", "focus"]);
		expect(fake.page.login.pass).toBe("second-saved-password");

		// Every later result keeps it out, a title that echoes it included.
		fake.page.title = "Signed in with second-saved-password";
		const navigated = await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/home",
		});
		expect(navigated.json.title).toBe("Signed in with <hidden password>");
		// The first login tried was filled too, for a moment.
		fake.page.title = "first-saved-password";
		expect((await mcp.tool("snapshot", { session_id })).json.title).toBe(
			"<hidden password>",
		);
		const shot = await mcp.tool("screenshot", { session_id });
		expect(shot.isError).toBe(true);
		expect(shot.json.message).toContain("holds a password");
	});

	it("fills the first saved login without a username, and says how many there are", async () => {
		const mcp = await connect(
			{},
			{
				profile: profileWithLogins([
					"https://example.com",
					"https://example.com",
				]),
			},
		);
		const session_id = await open(mcp, { profile: true });
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/login",
		});
		fake.page.login = fake.loginForm(SAVED);
		const filled = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "user",
		});
		expect(filled.json).toEqual({
			filled: "user",
			username: "ada@example.com",
			saved_logins: 2,
		});
		expect(filled.text).not.toContain("first-saved-password");
	});

	it("presses nothing where the profile saved no login, since Enter would submit the form", async () => {
		const mcp = await connect(
			{},
			{ profile: profileWithLogins(["https://elsewhere.example"]) },
		);
		const session_id = await open(mcp, { profile: true });
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/login",
		});
		fake.page.login = fake.loginForm(SAVED);
		calls.length = 0;
		const refused = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "user",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain(
			"no saved login for https://example.com",
		);
		expect(pageCalls("key")).toEqual([]);
	});

	it("leaves no login filled when none has the username asked for", async () => {
		const mcp = await connect(
			{},
			{
				profile: profileWithLogins([
					"https://example.com",
					"https://example.com",
				]),
			},
		);
		const session_id = await open(mcp, { profile: true });
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/login",
		});
		fake.page.login = fake.loginForm(SAVED);
		const refused = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "user",
			username: "eve@example.com",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain(
			"None of the 2 saved logins for https://example.com is eve@example.com",
		);
		expect(fake.page.login).toMatchObject({ user: "", pass: "" });
	});

	it("fills a saved login only in a profile session, and picks one only from the username field", async () => {
		const mcp = await connect(
			{},
			{ profile: profileWithLogins(["https://example.com"]) },
		);
		const plain = await open(mcp);
		await mcp.tool("navigate", {
			session_id: plain,
			url: "https://example.com/login",
		});
		fake.page.login = fake.loginForm(SAVED);
		const notProfile = await mcp.tool("fill_saved_login", {
			session_id: plain,
			ref: "user",
		});
		expect(notProfile.json.message).toContain("profile: true");

		const session_id = await open(mcp, { profile: true });
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/login",
		});
		const fromPassword = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "pass",
			username: "ada@example.com",
		});
		expect(fromPassword.json.message).toContain("username field");
		// From the password field of a form without a username: no username back.
		const filled = await mcp.tool("fill_saved_login", {
			session_id,
			ref: "pass",
		});
		expect(filled.json).toEqual({ filled: "pass", saved_logins: 1 });
	});

	it("hides a password the person typed from every result, not only the snapshot", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		// As after a hand_off: typed in the window, no configured secret.
		fake.page.login = { ...fake.loginForm(), pass: "typed-during-handoff" };
		fake.page.title = "Welcome typed-during-handoff";
		const clicked = await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/next",
		});
		expect(clicked.json.title).toBe("Welcome <hidden password>");
		// Too short to redact out of ordinary text; a snapshot's field still hides it.
		fake.page.login.pass = "abc";
		fake.page.title = "abc";
		expect(
			(await mcp.tool("navigate", { session_id, url: "https://example.com/" }))
				.json.title,
		).toBe("abc");
	});

	it("removes the profile copy when the browser goes away", async () => {
		const mcp = await connect({}, { profile: makeProfile() });
		const session_id = await open(mcp, { profile: true });
		const copy: string = pageCalls("launch")[0].options.user_data_dir;
		mcp.launched[0].crash();
		await expect.poll(() => fs.existsSync(copy)).toBe(false);
		expect((await mcp.tool("snapshot", { session_id })).isError).toBe(true);
	});

	it("keeps serving when a profile copy cannot be removed", async () => {
		const mcp = await connect({}, { profile: makeProfile() });
		const session_id = await open(mcp, { profile: true });
		const copy: string = pageCalls("launch")[0].options.user_data_dir;
		// Regression: removal ran synchronously in the browser's close event and
		// threw (ENOTEMPTY in a real run), which ended the server process.
		fs.chmodSync(copy, 0o500);
		try {
			mcp.launched[0].crash();
			await new Promise((resolve) => setTimeout(resolve, 1500));
			expect((await mcp.tool("snapshot", { session_id })).isError).toBe(true);
			expect((await mcp.tool("session_open")).isError).toBe(false);
		} finally {
			fs.chmodSync(copy, 0o700);
			fs.rmSync(copy, { recursive: true, force: true });
		}
	});

	it("refuses a profile that is not the engine's, and a failed launch keeps no copy", async () => {
		const chromium = fs.mkdtempSync(
			path.join(os.tmpdir(), "camoucore-mcp-test-"),
		);
		fs.writeFileSync(path.join(chromium, "Local State"), "{}");
		const wrong = await connect({}, { profile: chromium });
		const refused = await wrong.tool("session_open", { profile: true });
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toContain("has no prefs.js");
		expect(pageCalls("launch")).toEqual([]);
		await client?.close();

		const before = new Set(fs.readdirSync(os.tmpdir()));
		const failing = await connect(
			{
				NewBrowser: async () => {
					throw new Error("no browser installed");
				},
			},
			{ profile: makeProfile() },
		);
		expect(
			(await failing.tool("session_open", { profile: true })).isError,
		).toBe(true);
		const left = fs
			.readdirSync(os.tmpdir())
			.filter(
				(name) =>
					!before.has(name) && name.startsWith("camoucore-mcp-profile-"),
			);
		expect(left).toEqual([]);
	});

	it("serves a live view only when asked to", async () => {
		const plain = await connect();
		expect((await plain.tool("session_open")).json).not.toHaveProperty(
			"live_view",
		);
		expect(client?.getInstructions()).not.toContain("live_view");
		await client?.close();
		await closeAll?.();

		const watched = await connect({}, { liveView: true });
		const opened = (await watched.tool("session_open")).json;
		expect(opened.live_view).toMatch(
			new RegExp(
				`^http://127\\.0\\.0\\.1:\\d+/[\\w-]{43}/${opened.session_id}$`,
			),
		);
		expect(client?.getInstructions()).toContain("live_view");
	});

	it("answers only under its token and this machine's host names", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const viewer = await fetch(live_view);
		expect(viewer.status).toBe(200);
		expect(viewer.headers.get("content-security-policy")).toContain(
			"default-src 'none'",
		);
		expect(await viewer.text()).toContain("<title>Camoutest live view</title>");

		const { origin, pathname, port } = new URL(live_view);
		const [, token, id] = pathname.split("/");
		for (const url of [
			`${origin}/${"A".repeat(token.length)}/${id}`,
			`${origin}/${token}/not-a-session`,
			`${origin}/${token}/${id}/frames`,
			`${origin}/${token}/${id}/events/more`,
			`${origin}/${token}`,
			`${origin}/`,
		]) {
			expect((await fetch(url)).status, url).toBe(404);
		}
		expect((await fetch(live_view, { method: "POST" })).status).toBe(404);
		// A page that rebinds its own host name to 127.0.0.1 still sends that name.
		expect(await statusAs(live_view, `attacker.example:${port}`)).toBe(404);
		expect(await statusAs(live_view, `localhost:${port}`)).toBe(200);
		expect(await (await fetch(live_view)).text()).toContain(
			"<title>Camoutest live view</title>",
		);
	});

	it("takes frames only while watched, without an aria snapshot", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		expect(pageCalls("screenshot")).toEqual([]);

		const stream = await events(`${live_view}/events`);
		expect(await stream.next()).toEqual(BLANK);
		expect(await stream.next()).toEqual({
			event: "frame",
			data: Buffer.from("not really a png").toString("base64"),
		});
		expect(pageCalls("screenshot")[0].options).toEqual({
			type: "jpeg",
			quality: 70,
			scale: "css",
			timeout: 5000,
		});
		// An aria snapshot would replace the refs the agent acts by.
		expect(pageCalls("ariaSnapshot")).toEqual([]);

		stream.close();
		// Within a few seconds of the last viewer leaving, a whole second passes
		// with no capture.
		const deadline = Date.now() + 10_000;
		let quiet = false;
		while (!quiet && Date.now() < deadline) {
			const taken = pageCalls("screenshot").length;
			await new Promise((resolve) => setTimeout(resolve, 1000));
			quiet = pageCalls("screenshot").length === taken;
		}
		expect(quiet).toBe(true);
	});

	it("shows nothing of a page that holds a secret or a password, or is off the allowed domains", async () => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
				allowedDomains: ["example.com"],
			},
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		const stream = await events(`${live_view}/events`);
		const frame = (event: LiveEvent) => event.event === "frame";
		const hidden = (reason: string) => (event: LiveEvent) =>
			event.event === "hidden" && event.data.includes(reason);
		// Each change is one the page shows, as typing or navigating is.
		let changes = 0;
		const change = (state: Partial<typeof fake.page>) => {
			Object.assign(fake.page, state);
			fake.page.image = Buffer.from(`page ${++changes}`);
		};
		await stream.until(frame);

		change({ fields: ["me hunter22"] });
		await stream.until(hidden("holds a secret"));
		change({ fields: [] });
		await stream.until(frame);

		change({ text: "You typed HUNTER22" });
		await stream.until(hidden("holds a secret"));
		change({ text: "Go" });
		await stream.until(frame);

		// Dots in its field, then text once a button shows it.
		change({ login: { ...fake.loginForm(), pass: "typed-by-hand" } });
		await stream.until(frame);
		change({ login: undefined, fields: ["typed-by-hand"] });
		await stream.until(hidden("holds a password"));
		change({ fields: [] });
		await stream.until(frame);

		change({ unannounced: "https://elsewhere.example/" });
		await stream.until(hidden("outside the allowed domains"));
		change({ unannounced: undefined });
		await stream.until(frame);
		stream.close();
	});

	it("checks no frame the page did not change: it shows nothing new", async () => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
			},
		);
		const { live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		await stream.next();
		const checks = pageCalls("textSearch").length;
		const taken = pageCalls("screenshot").length;
		await until(() => pageCalls("screenshot").length >= taken + 3);
		expect(pageCalls("textSearch").length).toBe(checks);
		stream.close();
	});

	it("shows no frame captured while the page navigated, even back onto the allowed domains", async () => {
		const mcp = await connect(
			{},
			{ liveView: true, allowedDomains: ["example.com"] },
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		const stream = await events(`${live_view}/events`);
		await stream.next();
		// One capture of the page that left, which is sent back to about:blank
		// before the check after it; the next is of about:blank.
		fake.page.duringScreenshot = (navigate: (url: string) => void) => {
			fake.page.image = Buffer.from("elsewhere");
			navigate("https://elsewhere.example/");
			fake.page.duringScreenshot = () => {
				fake.page.image = Buffer.from("blank");
				fake.page.duringScreenshot = undefined;
			};
		};
		const seen: string[] = [];
		await stream.until((event) => {
			seen.push(Buffer.from(event.data, "base64").toString());
			return event.data === Buffer.from("blank").toString("base64");
		});
		expect(seen).not.toContain("elsewhere");
		stream.close();
	});

	it("learns a password the page holds while its pixels stay the same", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		expect(await stream.next()).toEqual(BLANK);
		expect((await stream.next()).event).toBe("frame");
		// Typed into a field that does not show, as one scrolled out of view.
		fake.page.login = { ...fake.loginForm(), pass: "typed-off-screen" };
		const taken = pageCalls("screenshot").length;
		await until(() => pageCalls("screenshot").length >= taken + 2);
		// Then shown as text where the field was.
		fake.page.login = undefined;
		fake.page.fields = ["typed-off-screen"];
		fake.page.image = Buffer.from("shown as text");
		expect(await stream.next()).toMatchObject({
			event: "hidden",
			data: expect.stringContaining("holds a password"),
		});
		stream.close();
	});

	it("tells a viewer that arrives while the page is hidden why", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		showPassword();
		const first = await events(`${live_view}/events`);
		await first.until((event) => event.event === "hidden");
		const second = await events(`${live_view}/events`);
		expect(await second.next()).toEqual(BLANK);
		expect(await second.next()).toMatchObject({
			event: "hidden",
			data: expect.stringContaining("holds a password"),
		});
		first.close();
		second.close();
	});

	it("drops frames for a viewer that is behind, but never why the page is hidden", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		// Frames far larger than the socket's buffers, each new, to a viewer that reads none.
		let changes = 0;
		fake.page.duringScreenshot = () => {
			fake.page.image = Buffer.alloc(4 * 1024 * 1024, ++changes);
		};
		const { response, close } = await pausedEvents(`${live_view}/events`);
		await until(() => pageCalls("screenshot").length >= 6);
		const taken = pageCalls("screenshot").length;
		showPassword();
		// The second read since finds the password, and the live view says so
		// before the third: all while the viewer is behind.
		const reads = () =>
			pageCalls("frameLocator").filter(
				(call) => call.css === "input[type=password]",
			).length;
		const hiddenFrom = reads();
		await until(() => reads() >= hiddenFrom + 3);

		let text = "";
		response.on("data", (chunk) => {
			text += chunk;
		});
		response.resume();
		await until(() => text.includes("event: hidden"));
		// Of the frames taken before it, only those sent before the viewer fell
		// behind arrive: each taken since was dropped, not queued for it.
		const sent = text.slice(0, text.indexOf("event: hidden"));
		expect(sent.split("event: frame").length - 1).toBeLessThan(taken - 1);
		close();
	});

	it("tells its viewers when the session closes, and serves it no more", async () => {
		const mcp = await connect({}, { liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		await stream.next();
		await mcp.tool("session_close", { session_id });
		await stream.until((event) => event.event === "closed");
		await expect(stream.next()).rejects.toThrow("ended");
		expect((await fetch(live_view)).status).toBe(404);
	});

	it("tells its viewers the session closed when the server shuts down", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		await stream.next();
		await closeAll?.();
		await stream.until((event) => event.event === "closed");
		await expect(stream.next()).rejects.toThrow("ended");
	});

	it("shuts down though a viewer stopped reading, or never asked for anything", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		// Frames far larger than the socket's buffers, which nothing compresses.
		fake.page.duringScreenshot = () => {
			fake.page.image = randomBytes(4 * 1024 * 1024);
		};
		const { close } = await pausedEvents(`${live_view}/events`);
		// A connection a browser opens ahead of a request it may never make.
		const spare = net.connect(Number(new URL(live_view).port), "127.0.0.1");
		await once(spare, "connect");
		spare.on("error", () => {});
		await until(() => pageCalls("screenshot").length >= 4);
		let down = false;
		void closeAll?.().then(() => {
			down = true;
		});
		try {
			await until(() => down);
		} finally {
			close();
			spare.destroy();
		}
	});

	it("sends a frame only when the page changed, and the last one to a viewer that arrives", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const data = (image: string) => Buffer.from(image).toString("base64");
		fake.page.image = Buffer.from("first");
		const first = await events(`${live_view}/events`);
		expect(await first.next()).toEqual(BLANK);
		expect(await first.next()).toEqual({ event: "frame", data: data("first") });
		const taken = pageCalls("screenshot").length;
		await until(() => pageCalls("screenshot").length >= taken + 3);
		// Unchanged captures are not sent: the next event is the next change.
		fake.page.image = Buffer.from("second");
		expect(await first.next()).toEqual({
			event: "frame",
			data: data("second"),
		});
		const second = await events(`${live_view}/events`);
		expect(await second.next()).toEqual(BLANK);
		expect(await second.next()).toEqual({
			event: "frame",
			data: data("second"),
		});

		// One that arrives while the page is hidden gets only why: the last frame
		// may show a value the session has since learned is a password.
		showPassword();
		fake.page.image = Buffer.from("typed");
		await first.until((event) => event.event === "hidden");
		const third = await events(`${live_view}/events`);
		expect(await third.next()).toEqual(BLANK);
		expect((await third.next()).event).toBe("hidden");
		fake.page.fields = [];
		expect(await third.next()).toEqual({ event: "frame", data: data("typed") });
		first.close();
		second.close();
		third.close();
	});

	it("names the page it shows as the agent is shown it", async () => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
			},
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		const url = () => stream.until((event) => event.event === "url");
		expect(await stream.next()).toEqual(BLANK);
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/?key=hunter22",
		});
		expect(await url()).toEqual({
			event: "url",
			data: "https://example.com/?key=<secret:password>",
		});
		// Hidden as a password the session has seen.
		fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com/?echo=typed-by-hand",
		});
		expect(await url()).toEqual({
			event: "url",
			data: "https://example.com/?echo=<hidden password>",
		});
		stream.close();
	});

	it("reads the page before naming a new URL its pixels did not change with", async () => {
		const mcp = await connect({}, { liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// Typed into a field nothing shows, and put in the URL by the page's
		// script: the pixels are as they were, and no call has read the field.
		fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
		fake.page.unannounced = "https://example.com/?p=typed-by-hand";
		expect(await stream.until((event) => event.event === "url")).toEqual({
			event: "url",
			data: "https://example.com/?p=<hidden password>",
		});
		stream.close();
	});

	it("names the page it went to only with a frame of it", async () => {
		const mcp = await connect({}, { liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// A capture across a navigation, which is dropped, then one of the page
		// it went to, held while the pointer moves: what came of the first is
		// sent before the pointer.
		let release = () => {};
		const held = new Promise<void>((resolve) => {
			release = resolve;
		});
		fake.page.duringScreenshot = (navigate: (url: string) => void) => {
			fake.page.image = Buffer.from("leaving");
			navigate("https://example.com/next");
			fake.page.duringScreenshot = () => {
				fake.page.image = Buffer.from("next");
				fake.page.duringScreenshot = undefined;
				return held;
			};
		};
		const taken = pageCalls("screenshot").length;
		await until(() => pageCalls("screenshot").length >= taken + 2);
		fake.page.cursor = { x: 1, y: 2 };
		const seen: string[] = [];
		const read = (event: LiveEvent) => {
			const data =
				event.event === "frame"
					? Buffer.from(event.data, "base64").toString()
					: event.data;
			seen.push(`${event.event} ${data}`);
			return event;
		};
		await stream.until((event) => read(event).event === "pointer");
		release();
		await stream.until((event) => read(event).event === "frame");
		expect(seen).toEqual([
			"pointer 1 2",
			"url https://example.com/next",
			"frame next",
		]);
		stream.close();
	});

	it("shows where the agent's pointer is and where it pressed, the page hidden or not", async () => {
		const mcp = await connect({}, { liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		const pointer = () => stream.until((event) => event.event === "pointer");
		fake.page.cursor = { x: 12, y: 34 };
		expect(await pointer()).toEqual({ event: "pointer", data: "12 34" });

		// The pointer is the agent's own input, not the page: shown while it is hidden.
		showPassword();
		fake.page.image = Buffer.from("typed");
		await stream.until((event) => event.event === "hidden");
		fake.page.cursor = { x: 56, y: 78 };
		await mcp.tool("click", { session_id, ref: "e2" });
		const seen: string[] = [];
		await stream.until((event) => {
			seen.push(`${event.event} ${event.data}`.trim());
			return event.event === "press";
		});
		// Pressed where the pointer was, which was sent first.
		expect(seen.slice(-2)).toEqual(["pointer 56 78", "press"]);
		// A point, pressed where humanize moved the pointer.
		await mcp.tool("click_at", { session_id, x: 90, y: 12 });
		await stream.until((event) => {
			seen.push(`${event.event} ${event.data}`.trim());
			return event.event === "press";
		});
		expect(seen.slice(-2)).toEqual(["pointer 90 12", "press"]);

		const arrived = await events(`${live_view}/events`);
		expect(await arrived.until((event) => event.event === "pointer")).toEqual({
			event: "pointer",
			data: "90 12",
		});
		arrived.close();
		stream.close();
	});

	it("takes frames less often when reading the page takes long", async () => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
			},
		);
		const { live_view } = (await mcp.tool("session_open")).json;
		// Every frame new, so every one is read; each read takes 300 ms.
		let changes = 0;
		fake.page.duringScreenshot = () => {
			fake.page.image = Buffer.from(`frame ${++changes}`);
		};
		fake.page.textDelay = 300;
		const stream = await events(`${live_view}/events`);
		await stream.next();
		const from = pageCalls("screenshot").length;
		await new Promise((resolve) => setTimeout(resolve, 3000));
		// A quarter of the time at most: no more than one capture per 1.2 s, where
		// one every 300 ms would be four times as many.
		expect(pageCalls("screenshot").length - from).toBeLessThanOrEqual(4);
		stream.close();
	});

	it("takes frames again at once after a look that was held up", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		let changes = 0;
		let held = 0;
		// Every frame new, and the third held up, as by a page that blocks.
		fake.page.duringScreenshot = async () => {
			if (++changes === 3) {
				await new Promise((resolve) => setTimeout(resolve, 1500));
				held = Date.now();
			}
			fake.page.image = Buffer.from(`frame ${changes}`);
		};
		const stream = await events(`${live_view}/events`);
		const fourth = Buffer.from("frame 4").toString("base64");
		await stream.until((event) => event.data === fourth);
		// Not three times as long as the look that was held up.
		expect(Date.now() - held).toBeLessThan(1500);
		stream.close();
	});

	it.each([
		["crashed", () => Promise.reject(new Error("Page crashed"))],
		["hangs", (answers: Promise<void>) => answers],
	])("says a page that %s is not answering, and shows it once it is", async (_, look) => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		let answer = () => {};
		const answers = new Promise<void>((resolve) => {
			answer = resolve;
		});
		fake.page.duringScreenshot = () => look(answers);
		expect(
			await stream.until((event) => event.event === "hidden"),
		).toMatchObject({ data: "The page is not answering." });
		// The same pixels as before, which are sent again all the same.
		fake.page.duringScreenshot = undefined;
		answer();
		await stream.until((event) => event.event === "frame");
		stream.close();
	});

	it("looks again after a look the page never answered, which takes no capture if it does", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const gate = () => {
			let open = () => {};
			const opened = new Promise<void>((resolve) => {
				open = resolve;
			});
			return { opened, open };
		};
		// As a read of a tab that hangs, once the agent has turned to another.
		const read = gate();
		fake.page.duringRead = () => read.opened;
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "hidden");
		// The next look's capture, held while the first look's read is answered.
		const capture = gate();
		fake.page.duringScreenshot = () => capture.opened;
		fake.page.duringRead = undefined;
		await until(() => pageCalls("screenshot").length === 1);
		read.open();
		await new Promise((resolve) => setTimeout(resolve, 300));
		expect(pageCalls("screenshot")).toHaveLength(1);
		capture.open();
		await stream.until((event) => event.event === "frame");
		stream.close();
	});

	it("shows a page soon after it answers again, however long it did not", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// Two looks in a row that each end as Playwright's timeout ends them.
		let ended = 0;
		fake.page.duringScreenshot = async () => {
			await new Promise((resolve) => setTimeout(resolve, 3000));
			ended++;
			throw new Error("page.screenshot: Timeout 3000ms exceeded.");
		};
		await until(() => ended === 2);
		fake.page.duringScreenshot = undefined;
		// At most the look under way, not a rest three times as long as one.
		await stream.until((event) => event.event === "frame", 5000);
		stream.close();
	});

	it("does not call a page that is slow to read one that does not answer", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		// Every frame new, so every one is read; the rests between them are long.
		let changes = 0;
		fake.page.duringScreenshot = () => {
			fake.page.image = Buffer.from(`frame ${++changes}`);
		};
		fake.page.duringRead = () =>
			new Promise((resolve) => setTimeout(resolve, 1500));
		const stream = await events(`${live_view}/events`);
		const seen: string[] = [];
		await stream.until((event) => {
			seen.push(event.event);
			return seen.filter((name) => name === "frame").length === 3;
		}, 20_000);
		expect(seen).not.toContain("hidden");
		stream.close();
	});

	it("sends a viewer that was behind the last frame once it reads again", async () => {
		const mcp = await connect({}, { liveView: true });
		const { live_view } = (await mcp.tool("session_open")).json;
		// Frames far larger than the socket's buffers, to a viewer that reads none.
		let changes = 0;
		fake.page.duringScreenshot = () => {
			fake.page.image = Buffer.alloc(4 * 1024 * 1024, ++changes);
		};
		const { response, close } = await pausedEvents(`${live_view}/events`);
		await until(() => pageCalls("screenshot").length >= 4);
		// Hidden, then shown again and still: its one frame comes while the
		// viewer is behind.
		showPassword();
		const reads = () => pageCalls("frameLocator").length;
		const hiddenFrom = reads();
		await until(() => reads() >= hiddenFrom + 8);
		fake.page.duringScreenshot = undefined;
		fake.page.fields = [];
		fake.page.image = Buffer.from("shown again");
		const taken = pageCalls("screenshot").length;
		await until(() => pageCalls("screenshot").length >= taken + 3);

		let text = "";
		response.on("data", (chunk) => {
			text += chunk;
		});
		response.resume();
		const last = `event: frame\ndata: ${Buffer.from("shown again").toString("base64")}\n\n`;
		await until(() => text.endsWith(last));
		expect(text).toContain("event: hidden");
		close();
	});

	it("refuses a screenshot of a page that holds a secret, without an aria snapshot", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		const session_id = await open(mcp);
		fake.page.fields = ["hunter22"];
		const inField = await mcp.tool("screenshot", { session_id });
		expect(inField.isError).toBe(true);
		expect(inField.json.message).toBe(
			"The page holds a secret, so it cannot be shown as pixels. snapshot shows the page as text, without it.",
		);
		fake.page.fields = [];
		fake.page.text = "Hello hunter22";
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("holds a secret");
		fake.page.text = "Go";
		expect((await mcp.tool("screenshot", { session_id })).isError).toBe(false);
		expect(pageCalls("ariaSnapshot")).toEqual([]);
	});

	it("shows no capture of a secret the page cleared while it was taken", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		const session_id = await open(mcp);
		fake.page.fields = ["hunter22"];
		fake.page.duringScreenshot = () => {
			fake.page.fields = [];
		};
		const shot = await mcp.tool("screenshot", { session_id });
		expect(shot.isError).toBe(true);
		expect(shot.json.message).toContain("holds a secret");
	});

	it("shows no capture taken while the page navigated, even back onto the allowed domains", async () => {
		const mcp = await connect({}, { allowedDomains: ["example.com"] });
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		// Off the domains while captured, and sent back to about:blank before the check.
		fake.page.duringScreenshot = (navigate: (url: string) => void) => {
			fake.page.duringScreenshot = undefined;
			navigate("https://elsewhere.example/");
		};
		const shot = await mcp.tool("screenshot", { session_id });
		expect(shot.isError).toBe(true);
		expect(JSON.stringify(shot.json)).not.toContain("not really a png");
		expect(shot.raw.content).toHaveLength(1);
	});

	it("keeps a password the session has seen out of pixels once the page shows it as text", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
		expect((await mcp.tool("screenshot", { session_id })).json.message).toBe(
			"The page holds a password, so it cannot be shown as pixels. snapshot shows the page as text, without it.",
		);
		// A "show password" button turned the field to text.
		fake.page.login = undefined;
		fake.page.fields = ["typed-by-hand"];
		expect((await mcp.tool("screenshot", { session_id })).isError).toBe(true);
		fake.page.fields = [];
		fake.page.text = "Your password is typed-by-hand";
		expect((await mcp.tool("screenshot", { session_id })).isError).toBe(true);
		fake.page.text = "Go";
		expect((await mcp.tool("screenshot", { session_id })).isError).toBe(false);
	});

	it.each([
		{
			tool: "type_secret",
			what: "a secret",
			args: { name: "password" },
			held: "holds a secret",
		},
		{
			tool: "type",
			what: "a secret's value",
			args: { text: "hunter22" },
			held: "holds a secret",
		},
		{
			tool: "type",
			what: "a password the session saw",
			args: { text: "typed-by-hand" },
			held: "holds a password",
			seen: true,
		},
	])("shows nothing while $tool puts in $what, the field holding only part of it", async ({
		tool,
		args,
		held,
		seen,
	}) => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
			},
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		if (seen) {
			// A password the session saw in a field the page has since emptied.
			fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
			await mcp.tool("snapshot", { session_id });
			fake.page.login = undefined;
		}
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// A key every quarter second, as often as frames are taken, into a field
		// that does not mask it: "hunt" is no secret to any check.
		fake.page.keyMs = 250;
		const typed = mcp.tool(tool, { session_id, ref: "e2", ...args });
		const shown: LiveEvent[] = [];
		const hiddenFor = async (reason: string) => {
			for (
				let event = await stream.next();
				!(event.event === "hidden" && event.data.includes(reason));
				event = await stream.next()
			) {
				shown.push(event);
			}
		};
		await hiddenFor("A secret is being entered");
		// A screenshot taken meanwhile is refused the same way.
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("A secret is being entered");
		await hiddenFor(held);
		expect((await typed).isError).toBe(false);
		expect(shown.filter((event) => event.event === "frame")).toEqual([]);
		stream.close();
	});

	it.each([
		["type", { text: "password123" }],
		["type_secret", { name: "password" }],
	])("shows a login while %s fills its password field, whose dots hide it", async (tool, args) => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "password123" } }),
			},
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		fake.page.login = { ...fake.loginForm(), user: "me@example.com" };
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		fake.page.keyMs = 100;
		const typed = mcp.tool(tool, { session_id, ref: "pass", ...args });
		const shown: LiveEvent[] = [];
		const last = Buffer.from("11 keys in").toString("base64");
		await stream.until((event) => {
			shown.push(event);
			return event.data === last;
		});
		expect((await typed).isError).toBe(false);
		expect(shown.filter((event) => event.event === "hidden")).toEqual([]);
		// The agent's own pixels are still refused.
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("holds a password");
		stream.close();
	});

	it("shows nothing of a secret going into a password field the page turns to text", async () => {
		const mcp = await connect(
			{},
			{
				liveView: true,
				secrets: new Secrets({ "example.com": { password: "hunter22" } }),
			},
		);
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		fake.page.login = fake.loginForm();
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		fake.page.unmasks = true;
		fake.page.keyMs = 250;
		const typed = mcp.tool("type_secret", {
			session_id,
			ref: "pass",
			name: "password",
		});
		const shown: LiveEvent[] = [];
		await stream.until((event) => {
			shown.push(event);
			return event.event === "hidden" && event.data.includes("holds a secret");
		});
		expect((await typed).isError).toBe(false);
		expect(shown.filter((event) => event.event === "frame")).toEqual([]);
		stream.close();
	});

	it("keeps hiding a password when a longer one starts with it", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		// Changing a password to one that only adds to it.
		for (const pass of ["Summer2025", "Summer2025!!"]) {
			fake.page.login = { ...fake.loginForm(), pass };
			await mcp.tool("snapshot", { session_id });
		}
		fake.page.login = undefined;
		fake.page.tree = "- text: Summer2025 is now Summer2025!!";
		expect((await mcp.tool("snapshot", { session_id })).json.snapshot).toBe(
			"- text: <hidden password> is now <hidden password>",
		);
	});

	it("keeps hiding a password when another field holds a longer one that starts with it", async () => {
		const mcp = await connect();
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		fake.page.login = {
			...fake.loginForm(),
			pass: "Summer2025",
			newPass: "Summer2025!!",
		};
		await mcp.tool("snapshot", { session_id });
		fake.page.login = undefined;
		fake.page.tree = "- text: Summer2025 is now Summer2025!!";
		expect((await mcp.tool("snapshot", { session_id })).json.snapshot).toBe(
			"- text: <hidden password> is now <hidden password>",
		);
	});

	it("forgets the part of a password it read while it was typed", async () => {
		const mcp = await connect({}, { liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		fake.page.login = fake.loginForm();
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// Slower than frames are taken, so most lengths of it are read.
		fake.page.keyMs = 300;
		await mcp.tool("type", { session_id, ref: "pass", text: "password1" });
		// "pass" and the rest are words again, on the page the login led to.
		fake.page.login = undefined;
		fake.page.tree = "- text: Your passport, not password1";
		expect((await mcp.tool("snapshot", { session_id })).json.snapshot).toBe(
			"- text: Your passport, not <hidden password>",
		);
		stream.close();
	});

	it("finds a secret or a seen password in a placeholder or an image's alt text, which the page draws", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "hunter22" } }) },
		);
		const session_id = await open(mcp);
		const shot = async () =>
			(await mcp.tool("screenshot", { session_id })).json.message;
		fake.page.placeholder = "e.g. HUNTER22";
		expect(await shot()).toContain("holds a secret");
		fake.page.placeholder = "Your name";
		fake.page.alt = "Your code is hunter22";
		expect(await shot()).toContain("holds a secret");
		fake.page.alt = "A cat";
		fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
		expect(await shot()).toContain("holds a password");
		fake.page.login = undefined;
		fake.page.alt = "typed-by-hand";
		expect(await shot()).toContain("holds a password");
	});

	it("finds a secret in the page's text in any case the redaction finds it", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { password: "kabc" } }) },
		);
		const session_id = await open(mcp);
		// U+212A KELVIN SIGN, which lowercases to "k".
		fake.page.text = "Kabc";
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("holds a secret");
	});

	it("shows a page when every secret is too short to hide", async () => {
		const mcp = await connect(
			{},
			{ secrets: new Secrets({ "example.com": { username: "dev" } }) },
		);
		const session_id = await open(mcp);
		fake.page.text = "A developer";
		expect((await mcp.tool("screenshot", { session_id })).isError).toBe(false);
	});

	it("keeps a typed one-time code out of results and pixels", async () => {
		const mcp = await connect(
			{},
			{
				secrets: new Secrets({
					"example.com": { otp: { totp: "JBSWY3DPEHPK3PXP" } },
				}),
			},
		);
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		await mcp.tool("type_secret", { session_id, ref: "e2", name: "otp" });
		const code: string = pageCalls("pressSequentially")[0].argument;
		expect(code).toMatch(/^\d{6}$/);
		fake.page.tree = `- textbox "Code" [ref=e2]: ${code}`;
		const snap = await mcp.tool("snapshot", { session_id });
		expect(snap.text).not.toContain(code);
		expect(snap.json.snapshot).toContain("<secret:otp>");
		fake.page.fields = [code];
		expect(
			(await mcp.tool("screenshot", { session_id })).json.message,
		).toContain("holds a secret");
	});
});

describe("fill_vault_login", () => {
	const ADA = {
		username: "ada@example.com",
		password: "ada-vault-password",
		otp: "424242",
	};
	const BOB = { username: "bob@example.com", password: "bob-vault-password" };

	/** A password manager holding these logins, which counts what it reveals. */
	function vaultOf(
		entries: { login: Omit<VaultLogin, "id">; credentials: Credentials }[],
	): Vault & { revealed: string[] } {
		const revealed: string[] = [];
		return {
			title: "TestVault",
			revealed,
			logins: async () =>
				entries.map((entry, index) => ({ id: String(index), ...entry.login })),
			credentials: async (id) => {
				revealed.push(id);
				return entries[Number(id)].credentials;
			},
		};
	}

	const vault = vaultOf([
		{
			login: { username: ADA.username, urls: ["example.com"] },
			credentials: ADA,
		},
		{
			login: { username: BOB.username, urls: ["https://example.com/login"] },
			credentials: BOB,
		},
		{
			login: { username: "eve@evil.example", urls: ["https://evil.example"] },
			credentials: {
				username: "eve@evil.example",
				password: "eve-vault-password",
			},
		},
	]);

	beforeEach(() => {
		calls.length = 0;
		fake.page.title = "A page";
		fake.page.login = fake.loginForm();
		vault.revealed.length = 0;
	});
	afterEach(async () => {
		await client?.close();
	});

	async function signInPage(): Promise<[Connected, string]> {
		const mcp = await connect({}, { vault });
		const session_id = await open(mcp);
		await mcp.tool("navigate", {
			session_id,
			url: "https://accounts.example.com/login",
		});
		return [mcp, session_id];
	}

	it("is offered only with a password manager", async () => {
		expect(await (await connect()).toolNames()).not.toContain(
			"fill_vault_login",
		);
		expect(await (await connect({}, { vault })).toolNames()).toContain(
			"fill_vault_login",
		);
	});

	it("shows no pixels while it types, on the live view or in a screenshot", async () => {
		const mcp = await connect({}, { vault, liveView: true });
		const { session_id, live_view } = (await mcp.tool("session_open")).json;
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		// Into a field that does not mask it: half a password matches no check.
		fake.page.keyMs = 100;
		try {
			const typed = mcp.tool("fill_vault_login", {
				session_id,
				ref: "e2",
				username: ADA.username,
				field: "password",
			});
			const shown: string[] = [];
			await stream.until((event) => {
				shown.push(event.event);
				return event.data.includes("A secret is being entered");
			});
			expect(shown).not.toContain("frame");
			expect(
				(await mcp.tool("screenshot", { session_id })).json.message,
			).toContain("A secret is being entered");
			expect((await typed).isError).toBe(false);
		} finally {
			fake.page.keyMs = 0;
			fake.page.fields = [];
			stream.close();
		}
	});

	it("types nothing into another site the page went to meanwhile", async () => {
		// As a page can while the person unlocks the manager.
		const slow: Vault = {
			...vault,
			credentials: async (id) => {
				fake.page.unannounced = "https://elsewhere.example/";
				return vault.credentials(id);
			},
		};
		const mcp = await connect({}, { vault: slow });
		const session_id = await open(mcp);
		await mcp.tool("navigate", { session_id, url: "https://example.com/" });
		try {
			const filled = await mcp.tool("fill_vault_login", {
				session_id,
				ref: "user",
				username: ADA.username,
			});
			expect(filled.isError).toBe(true);
			expect(filled.json.message).toContain("left https://example.com");
			expect(pageCalls("pressSequentially")).toEqual([]);
		} finally {
			fake.page.unannounced = undefined;
		}
	});

	it("types the picked login into the form, and never shows its password", async () => {
		const [mcp, session_id] = await signInPage();
		const filled = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "BOB@example.com",
			submit: true,
		});
		expect(filled.isError, filled.text).toBe(false);
		expect(filled.json).toEqual({
			filled: "user",
			username: "bob@example.com",
			password: "typed",
		});
		expect(fake.page.login.user).toBe("bob@example.com");
		expect(fake.page.login.pass).toBe("bob-vault-password");
		// Only the login asked for left the manager.
		expect(vault.revealed).toEqual(["1"]);
		// Enter goes to the last field typed.
		expect(calls.filter((c) => c.action === "press")).toEqual([
			{ action: "press", selector: "password field", argument: "Enter" },
		]);
		// No result shows it, the calls' own echo included.
		fake.page.title = "Welcome back, bob-vault-password";
		const after = await mcp.tool("snapshot", { session_id });
		expect(after.json.title).toBe("Welcome back, <hidden password>");
	});

	it("picks no account by itself when the site has several", async () => {
		const [mcp, session_id] = await signInPage();
		const refused = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toBe(
			"TestVault has 2 logins for https://accounts.example.com; pick one by username: ada@example.com, bob@example.com.",
		);
		const missing = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "eve@evil.example",
		});
		expect(missing.json.message).toContain("None of the TestVault logins");
		expect(vault.revealed).toEqual([]);
		expect(fake.page.login.user).toBe("");
	});

	it("fills only on the login's own site", async () => {
		const mcp = await connect({}, { vault });
		const session_id = await open(mcp);
		// A look-alike host is not a subdomain of example.com.
		await mcp.tool("navigate", {
			session_id,
			url: "https://example.com-login.test/login",
		});
		const refused = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "ada@example.com",
		});
		expect(refused.isError).toBe(true);
		expect(refused.json.message).toBe(
			"TestVault has no login for https://example.com-login.test. hand_off lets the person sign in.",
		);
		// Nor on plain http, for a login saved for https.
		await mcp.tool("navigate", { session_id, url: "http://example.com/login" });
		expect(
			(await mcp.tool("fill_vault_login", { session_id, ref: "user" })).isError,
		).toBe(true);
		expect(vault.revealed).toEqual([]);
	});

	it("fills a sign-in that asks for the password on the next page, then its one-time code", async () => {
		const [mcp, session_id] = await signInPage();
		fake.page.login.passwordHidden = true;
		const first = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "ada@example.com",
		});
		expect(first.json).toEqual({
			filled: "user",
			username: "ada@example.com",
			password:
				'not on this page: fill_vault_login with field "password" on the next step',
		});
		expect(fake.page.login.pass).toBe("");

		fake.page.login.passwordHidden = false;
		const second = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "pass",
			username: "ada@example.com",
		});
		expect(second.json).toEqual({
			filled: "pass",
			username: "ada@example.com",
			password: "typed",
		});
		expect(fake.page.login.pass).toBe("ada-vault-password");

		fake.page.login.user = "";
		const code = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "ada@example.com",
			field: "otp",
		});
		expect(code.json).toEqual({
			filled: "user",
			username: "ada@example.com",
			otp: "typed",
		});
		expect(fake.page.login.user).toBe("424242");
		fake.page.title = "Code 424242 accepted";
		expect((await mcp.tool("snapshot", { session_id })).json.title).toBe(
			"Code <hidden password> accepted",
		);

		const noCode = await mcp.tool("fill_vault_login", {
			session_id,
			ref: "user",
			username: "bob@example.com",
			field: "otp",
		});
		expect(noCode.json.message).toBe(
			"That TestVault login has no one-time code.",
		);
	});
});

/** A live view's event stream that is not read until the test resumes it. */
function pausedEvents(
	url: string,
): Promise<{ response: http.IncomingMessage; close(): void }> {
	return new Promise((resolve, reject) => {
		// Asked for as a browser asks, whose streams may be sent some other way.
		const headers = { "accept-encoding": "gzip, deflate, br, zstd" };
		const request = http.get(url, { headers }, (response) => {
			response.pause();
			resolve({ response, close: () => request.destroy() });
		});
		request.on("error", reject);
	});
}

/** The page shows as text a password one of its fields holds. */
function showPassword(): void {
	fake.page.login = { ...fake.loginForm(), pass: "typed-by-hand" };
	fake.page.fields = ["typed-by-hand"];
}

/** Polls `done` until it holds, failing after ten seconds. */
async function until(done: () => boolean): Promise<void> {
	const deadline = Date.now() + 10_000;
	while (!done()) {
		if (Date.now() > deadline) throw new Error(`still not ${done}`);
		await new Promise((resolve) => setTimeout(resolve, 20));
	}
}

/** The status a live view answers with when the request names `host`. */
function statusAs(url: string, host: string): Promise<number> {
	return new Promise((resolve, reject) => {
		http
			.get(url, { headers: { host } }, (response) => {
				response.resume();
				resolve(response.statusCode ?? 0);
			})
			.on("error", reject);
	});
}
