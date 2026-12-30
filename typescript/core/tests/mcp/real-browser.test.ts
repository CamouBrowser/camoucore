/**
 * The built server driving a real launcher's browser, humanized, on local
 * pages: a form, and a login whose secret is typed, redacted and kept on its
 * domain. CAMOUCORE_MCP_LAUNCHER names the launcher (camoufox or camouwolf),
 * whose browser must be installed; the server runs as that launcher's bin
 * does, `<launcher> mcp`.
 */
import fs from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { prerequisite } from "../prereq.js";
import { events, type LiveEvent } from "./events.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const LAUNCHER = process.env.CAMOUCORE_MCP_LAUNCHER ?? "";

const PASSWORD = "correct-horse-battery-iris";
/** Never typed or shown: every look at a page searches for it too, in a selector its quotes and >> must not break. */
const QUOTED = `say "it's 5>>4\``;

/** The pages by path; `{other}` is this server's origin under another host name. */
const PAGES: Record<string, string> = {
	"/": `<!doctype html><title>Form</title>
<label>Name <input id="name"></label>
<label>PIN <input type="password"></label>
<button onclick="document.querySelector('p').textContent = 'Hello ' + document.getElementById('name').value">Greet</button>
<p>Nobody yet</p>`,
	"/login": `<!doctype html><title>Log in</title>
<label>Password <input id="password" type="password"></label>
<button onclick="document.querySelector('p').textContent = 'You typed ' + document.getElementById('password').value">Show</button>
<p>Nothing typed</p>
<iframe src="{other}/frame"></iframe>
<a href="{other}/">Elsewhere</a>`,
	"/frame": `<!doctype html><label>Card password <input type="password"></label>`,
	"/links": `<!doctype html><title>Links</title><h1>Links</h1><p>Done here? <a href="/">Back to the form</a></p>`,
	"/opens": `<!doctype html><title>Opens</title><h1>Opens</h1><a href="/closes" target="_blank">Sign in</a>`,
	"/closes": `<!doctype html><title>Closes</title><h1>Closes</h1><button onclick="window.close()">Allow</button>`,
	// An embedded widget: a frame in a closed shadow root, whose button is
	// in another. Firefox's snapshot reaches neither (Chromium's reaches both).
	// A press tells the page.
	"/widget": `<!doctype html><title>Widget</title><h1>Widget</h1><div id="host"></div>
<script>
const frame = document.createElement("iframe");
frame.src = "/widget-frame";
frame.style.cssText = "width: 300px; height: 65px; border: 0";
document.getElementById("host").attachShadow({ mode: "closed" }).append(frame);
addEventListener("message", (event) => { if (event.data === "pressed") document.title = "Pressed"; });
</script>`,
	"/widget-frame": `<!doctype html><body style="margin: 0"><div id="box"></div>
<script>
const root = document.getElementById("box").attachShadow({ mode: "closed" });
root.innerHTML = '<button style="width: 300px; height: 65px">Press</button>';
root.querySelector("button").addEventListener("click", () => parent.postMessage("pressed", "*"));
</script>`,
	// The secret uppercased as a page under a Turkish identity does, i as İ.
	"/turkish": `<!doctype html><meta charset="utf-8"><title>Kod</title><p>${PASSWORD.toLocaleUpperCase("tr")}</p>`,
	// A secret in a plain field, then in the page's text once saved.
	"/account": `<!doctype html><title>Account</title>
<label>Recovery phrase <input id="phrase"></label>
<button onclick="const field = document.getElementById('phrase'); document.querySelector('p').textContent = 'Saved ' + field.value; field.value = ''">Save</button>
<button onclick="document.querySelector('p').textContent = 'Nothing saved'">Forget</button>
<p>Nothing saved</p>`,
	// A button whose name changes when clicked, so its next aria snapshot gives it a new ref.
	"/toggle": `<!doctype html><title>Toggle</title>
<button onclick="this.textContent = this.textContent === 'Show' ? 'Hide' : 'Show'">Show</button>`,
	// A dashboard in a frame, drawn as React draws: a re-render swaps every node
	// for an identical new one, and the bucket picker's list redraws its options
	// whenever the pointer moves onto one, as Downshift-style lists do.
	"/dash": `<!doctype html><title>Dash</title><iframe src="/dash-frame" width="800" height="500"></iframe>`,
	"/dash-frame": `<!doctype html><title>Buckets</title>
<div id="app"></div>
<button onclick="draw()">Redraw</button>
<button onclick="document.getElementById('app').innerHTML = ''">Clear</button>
<label>Buckets <input role="combobox" aria-expanded="false" aria-controls="list" id="pick"></label>
<p id="chosen">None chosen</p>
<ul role="listbox" id="list" hidden></ul>
<script>
const NAMES = ["artifacts", "data", "state"];
const pick = document.getElementById("pick"), list = document.getElementById("list");
let highlighted = -1;
function made() { document.getElementById("chosen").textContent = "Made one"; }
function draw() {
  document.getElementById("app").innerHTML = '<a href="#made" onclick="made()">Create bucket</a>';
}
function options() {
  const names = NAMES.filter((name) => name.includes(pick.value));
  list.innerHTML = names.map((name, i) => '<li role="option" aria-selected="' + (i === highlighted) + '">' + name + '</li>').join("");
  list.hidden = !names.length;
  for (const [i, item] of [...list.children].entries()) {
    item.onpointerover = () => { if (i !== highlighted) { highlighted = i; options(); } };
    item.onmousedown = (event) => event.preventDefault();
    item.onclick = () => { document.getElementById("chosen").textContent = "Chose " + item.textContent; list.hidden = true; };
  }
}
pick.oninput = () => { highlighted = -1; options(); };
draw();
</script>`,
	// Loaded only once its font is, which the site holds back.
	"/font": `<!doctype html><title>Font</title>
<style>@font-face { font-family: held; src: url(/held.woff2) } h1 { font-family: held }</style>
<h1>Set in a slow font</h1>`,
	// One file input as itself, and one behind a button, as most sites style it.
	"/upload": `<!doctype html><title>Upload</title>
<nav><a href="#">Home</a><a href="#">Help</a></nav>
<form aria-label="Documents">
<label>Letter <input type="file" id="letter"></label>
<input type="file" id="hidden" hidden>
<button type="button" onclick="document.getElementById('hidden').click()">Choose invoice</button>
<button type="button" onclick="document.querySelector('output').textContent = [...document.querySelectorAll('input[type=file]')].map((input) => input.files[0]?.name ?? 'none').join(', ')">Check</button>
<output>Nothing chosen</output>
</form>`,
};

describe.runIf(
	prerequisite(
		"CAMOUCORE_MCP_LAUNCHER",
		Boolean(LAUNCHER),
		"the launcher to drive (camoufox or camouwolf), with its browser installed",
	),
)(`camoucore-mcp on ${LAUNCHER}`, () => {
	let site: http.Server;
	let url: string;
	let client: Client;
	let uploads: string;
	/** The answer to the request for the font, which the site holds back, once it is made. */
	let holdFont: (response: http.ServerResponse) => void;
	const heldFont = new Promise<http.ServerResponse>((resolve) => {
		holdFont = resolve;
	});

	beforeAll(async () => {
		site = http.createServer((request, response) => {
			if (request.url === "/held.woff2") {
				holdFont(response);
				return;
			}
			const port = (site.address() as AddressInfo).port;
			response.setHeader("Content-Type", "text/html");
			response.end(
				(PAGES[request.url ?? ""] ?? "").replaceAll(
					"{other}",
					`http://localhost:${port}`,
				),
			);
		});
		await new Promise<void>((resolve) => site.listen(0, "127.0.0.1", resolve));
		const origin = `http://127.0.0.1:${(site.address() as AddressInfo).port}`;
		url = `${origin}/`;
		// The secret and the allowed domain are this origin; localhost, the
		// same server under another name, is outside both.
		const secrets = path.join(
			fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-")),
			"secrets.json",
		);
		fs.writeFileSync(
			secrets,
			JSON.stringify({ [origin]: { password: PASSWORD, quoted: QUOTED } }),
			{
				mode: 0o600,
			},
		);
		uploads = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-uploads-"));
		fs.writeFileSync(path.join(uploads, "letter.pdf"), "%PDF-1.4");
		fs.writeFileSync(path.join(uploads, "invoice.pdf"), "%PDF-1.4");
		client = new Client({ name: "test", version: "1.0.0" });
		await client.connect(
			new StdioClientTransport({
				command: process.execPath,
				args: [
					path.join(HERE, "..", "..", "..", "dist", LAUNCHER, "src", "cli.js"),
					"mcp",
					"--secrets",
					secrets,
					"--allowed-domains",
					origin,
					"--uploads",
					uploads,
					"--live-view",
				],
				env: process.env as Record<string, string>,
				stderr: "inherit",
			}),
		);
	});

	afterAll(async () => {
		await client?.close();
		site?.close();
		if (uploads) fs.rmSync(uploads, { recursive: true, force: true });
	});

	const call = async (name: string, args: Record<string, unknown> = {}) => {
		const raw: any = await client.callTool(
			{ name, arguments: args },
			undefined,
			{ timeout: 120_000 },
		);
		const text: string = raw.content[0].text;
		expect(text).not.toContain(PASSWORD);
		return { isError: Boolean(raw.isError), json: JSON.parse(text) };
	};
	const tool = async (name: string, args: Record<string, unknown> = {}) => {
		const { isError, json } = await call(name, args);
		expect(isError, JSON.stringify(json)).toBe(false);
		return json;
	};
	const refusal = async (name: string, args: Record<string, unknown>) => {
		const { isError, json } = await call(name, args);
		expect(isError, JSON.stringify(json)).toBe(true);
		return json.message as string;
	};

	/** The ref the latest snapshot gives the line containing `label`. */
	const refOf = (snapshot: string, label: string) => {
		const line = snapshot.split("\n").find((l) => l.includes(label));
		const ref = line?.match(/\[ref=((?:f\d+)?e\d+)\]/)?.[1];
		expect(ref, `${label} in\n${snapshot}`).toBeDefined();
		return ref as string;
	};

	it("fills a form and clicks by ref", async () => {
		const { session_id } = await tool("session_open");
		expect((await tool("navigate", { session_id, url })).status).toBe(200);

		let { snapshot } = await tool("snapshot", { session_id });
		await tool("type", {
			session_id,
			ref: refOf(snapshot, 'textbox "Name"'),
			text: "Ada",
		});
		await tool("click", { session_id, ref: refOf(snapshot, 'button "Greet"') });
		// As a person would during a hand_off: a password no secret configures.
		await tool("type", {
			session_id,
			ref: refOf(snapshot, 'textbox "PIN"'),
			text: "typed-by-hand",
		});

		({ snapshot } = await tool("snapshot", { session_id }));
		expect(snapshot).toContain("Hello Ada");
		expect(
			snapshot.split("\n").find((l) => l.includes('textbox "PIN"')),
		).toMatch(/: <hidden password>$/);
		expect(snapshot).not.toContain("typed-by-hand");
		expect(await tool("session_close", { session_id })).toEqual({
			closed: true,
		});
	});

	it("answers a click with the page its link led to", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}links` });
		const { snapshot } = await tool("snapshot", { session_id });
		expect(
			await tool("click", {
				session_id,
				ref: refOf(snapshot, 'link "Back to the form"'),
			}),
		).toMatchObject({ url });
		expect((await tool("snapshot", { session_id })).title).toBe("Form");
		await tool("session_close", { session_id });
	});

	it("answers a click that closes its own tab with the tab left", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}opens` });
		let { snapshot } = await tool("snapshot", { session_id });
		await tool("click", { session_id, ref: refOf(snapshot, "Sign in") });
		// Playwright tells of a tab once it has its page, which the click does not wait for.
		const tabs = async () => (await tool("tabs", { session_id })).tabs;
		await expect.poll(tabs, { timeout: 10_000 }).toHaveLength(2);
		await tool("switch_tab", { session_id, index: 1 });
		({ snapshot } = await tool("snapshot", { session_id }));
		expect(
			await tool("click", { session_id, ref: refOf(snapshot, "Allow") }),
		).toMatchObject({
			url: `${url}opens`,
			tab_closed: expect.stringContaining("tab 0"),
		});
		expect(await tabs()).toHaveLength(1);
		await tool("session_close", { session_id });
	});

	it("clicks a point inside a frame in a closed shadow root, as the snapshot lists it", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}widget` });
		const { frames } = await tool("snapshot", { session_id });
		const widget = frames.find(
			(frame: { url: string }) => frame.url === `${url}widget-frame`,
		);
		expect(widget.box.width).toBe(300);
		await tool("click_at", {
			session_id,
			x: widget.box.x + widget.box.width / 2,
			y: widget.box.y + widget.box.height / 2,
		});
		expect((await tool("snapshot", { session_id })).title).toBe("Pressed");
		await tool("session_close", { session_id });
	});

	it("keeps the agent's refs when it shows the page as pixels", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}toggle` });
		const { snapshot } = await tool("snapshot", { session_id });
		const toggle = refOf(snapshot, 'button "Show"');
		await tool("click", { session_id, ref: toggle });
		await tool("screenshot", { session_id });
		await tool("click", { session_id, ref: toggle });
		expect(
			(await tool("snapshot", { session_id, find: "button" })).snapshot,
		).toContain('button "Show"');
		await tool("session_close", { session_id });
	});

	it("finds a secret the page cases as Turkish does", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}turkish` });
		expect(await refusal("screenshot", { session_id })).toContain(
			"holds a secret",
		);
		await tool("session_close", { session_id });
	});

	it("shows the session live, and nothing while it holds a secret", async () => {
		const { session_id, live_view } = await tool("session_open");
		const viewer = await fetch(live_view);
		expect(viewer.status).toBe(200);
		await tool("navigate", { session_id, url: `${url}toggle` });
		const toggle = refOf(
			(await tool("snapshot", { session_id })).snapshot,
			'button "Show"',
		);

		// Watched from here: the page is still, so a frame after the first is
		// one the click changed.
		const stream = await events(`${live_view}/events`);
		const frame = (event: LiveEvent) => event.event === "frame";
		const secret = (event: LiveEvent) =>
			event.event === "hidden" && event.data.includes("holds a secret");
		expect(await stream.next()).toEqual({ event: "url", data: `${url}toggle` });
		const jpeg = Buffer.from((await stream.until(frame)).data, "base64");
		expect(jpeg.subarray(0, 3)).toEqual(Buffer.from([0xff, 0xd8, 0xff]));
		// Watching takes no aria snapshot, so a ref the page has renamed since
		// the agent's snapshot still works once a frame of it has been checked.
		await tool("click", { session_id, ref: toggle });
		// The frame the click changed, and the humanized pointer, which moved
		// and then pressed.
		const seen: LiveEvent[] = [];
		await stream.until((event) => {
			seen.push(event);
			return seen.some(frame) && seen.some(({ event }) => event === "press");
		});
		const moved = seen.findIndex(({ event }) => event === "pointer");
		expect(seen[moved]?.data).toMatch(/^\d+(\.\d+)? \d+(\.\d+)?$/);
		expect(seen.findIndex(({ event }) => event === "press")).toBeGreaterThan(
			moved,
		);
		await tool("click", { session_id, ref: toggle });

		await tool("navigate", { session_id, url: `${url}account` });
		const { snapshot } = await tool("snapshot", { session_id });
		// The account page's first frame: frames of the toggle may still be queued.
		await stream.until(
			(event) => event.event === "url" && event.data === `${url}account`,
		);
		await stream.until(frame);
		// Nothing while it goes in, key by key, to a field that shows it: the
		// field holds only part of it until the last key.
		// Typed at a person's pace, 3 to 12 s, so its events are read once it is in.
		await tool("type_secret", {
			session_id,
			ref: refOf(snapshot, 'textbox "Recovery phrase"'),
			name: "password",
		});
		const typing: LiveEvent[] = [];
		await stream.until((event) => {
			typing.push(event);
			return secret(event);
		});
		expect(typing.filter(frame)).toEqual([]);
		// Saved: out of the field and into the page's text.
		await tool("click", { session_id, ref: refOf(snapshot, 'button "Save"') });
		expect(await refusal("screenshot", { session_id })).toContain(
			"holds a secret",
		);
		await tool("click", {
			session_id,
			ref: refOf(snapshot, 'button "Forget"'),
		});
		await stream.until(frame);

		await tool("session_close", { session_id });
		await stream.until((event) => event.event === "closed");
		stream.close();
	});

	it("shows a login while its password goes in as dots, until the page shows it as text", async () => {
		const { session_id, live_view } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}login` });
		const { snapshot } = await tool("snapshot", { session_id });
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		await tool("type_secret", {
			session_id,
			ref: refOf(snapshot, 'textbox "Password"'),
			name: "password",
		});
		// Shown as it went in: the next word is a frame, not that it is hidden.
		const shown = await stream.until((event) =>
			/frame|hidden/.test(event.event),
		);
		expect(shown.event).toBe("frame");
		await tool("click", { session_id, ref: refOf(snapshot, 'button "Show"') });
		const hidden = await stream.until((event) => event.event === "hidden");
		expect(hidden.data).toContain("holds a secret");
		await tool("session_close", { session_id });
		stream.close();
	});

	it("shows a page live while a font it uses is still loading", async () => {
		const { session_id, live_view } = await tool("session_open");
		const stream = await events(`${live_view}/events`);
		await stream.until((event) => event.event === "frame");
		const loaded = tool("navigate", { session_id, url: `${url}font` });
		// Named with a frame of it, before the site sends the font.
		await stream.until((event) => event.data === `${url}font`);
		await stream.until((event) => event.event === "frame");
		(await heldFont).writeHead(404).end();
		await loaded;
		await tool("session_close", { session_id });
		stream.close();
	});

	it("reads one part of the page, and acts on the refs it gives", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}upload` });

		const whole = (await tool("snapshot", { session_id })).snapshot as string;
		const formRef = refOf(whole, 'form "Documents"');
		const found = (await tool("snapshot", { session_id, find: "choose" }))
			.snapshot as string;
		expect(found).toContain('button "Choose invoice"');
		expect(found).not.toContain("Help");

		const form = (await tool("snapshot", { session_id, ref: formRef }))
			.snapshot as string;
		expect(form).toContain('button "Check"');
		expect(form).not.toContain('link "Help"');
		expect(form.length).toBeLessThan(whole.length);

		// A file input itself, and a button that opens a picker.
		expect(
			await tool("upload_file", {
				session_id,
				ref: refOf(form, 'button "Letter"'),
				files: ["letter.pdf"],
			}),
		).toMatchObject({ uploaded: ["letter.pdf"] });
		await tool("upload_file", {
			session_id,
			ref: refOf(form, 'button "Choose invoice"'),
			files: ["invoice.pdf"],
		});
		await tool("click", { session_id, ref: refOf(form, 'button "Check"') });
		const result = (await tool("snapshot", { session_id, find: ".pdf" }))
			.snapshot as string;
		expect(result).toContain("letter.pdf, invoice.pdf");

		expect(
			await refusal("upload_file", {
				session_id,
				ref: refOf(form, 'button "Letter"'),
				files: ["../secrets.json"],
			}),
		).toContain("outside the uploads directory");
		await tool("session_close", { session_id });
	});

	it("acts on a ref whose node the page has since replaced, in a frame", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}dash` });

		let { snapshot } = await tool("snapshot", { session_id });
		const create = refOf(snapshot, 'link "Create bucket"');
		await tool("click", {
			session_id,
			ref: refOf(snapshot, 'button "Redraw"'),
		});
		// The snapshot's node is gone; the link it named is found again.
		await tool("click", { session_id, ref: create });
		({ snapshot } = await tool("snapshot", { session_id, find: "made one" }));
		expect(snapshot).toContain("Made one");

		// An option in a list that redraws as the pointer reaches it.
		({ snapshot } = await tool("snapshot", { session_id }));
		await tool("type", {
			session_id,
			ref: refOf(snapshot, 'combobox "Buckets"'),
			text: "dat",
		});
		({ snapshot } = await tool("snapshot", { session_id, find: "option" }));
		await tool("click", { session_id, ref: refOf(snapshot, 'option "data"') });
		({ snapshot } = await tool("snapshot", { session_id, find: "chose" }));
		expect(snapshot).toContain("Chose data");

		// What is truly gone is refused at once, not after the action's timeout.
		({ snapshot } = await tool("snapshot", { session_id }));
		const gone = refOf(snapshot, 'link "Create bucket"');
		await tool("click", { session_id, ref: refOf(snapshot, 'button "Clear"') });
		const started = Date.now();
		expect(await refusal("click", { session_id, ref: gone })).toContain(
			"Take a new snapshot",
		);
		expect(Date.now() - started).toBeLessThan(10_000);
		await tool("session_close", { session_id });
	});

	it("types a secret only on its domain and never shows it", async () => {
		const { session_id } = await tool("session_open");
		await tool("navigate", { session_id, url: `${url}login` });
		const login = await tool("snapshot", { session_id });
		expect(login.secrets_here).toEqual(["password", "quoted"]);
		let snapshot: string = login.snapshot;

		// The iframe is another origin: the page's URL matches, its frame's does not.
		expect(
			await refusal("type_secret", {
				session_id,
				ref: refOf(snapshot, 'textbox "Card password"'),
				name: "password",
			}),
		).toContain("this field's frame is at http://localhost:");

		await tool("type_secret", {
			session_id,
			ref: refOf(snapshot, 'textbox "Password"'),
			name: "password",
		});
		await tool("click", { session_id, ref: refOf(snapshot, 'button "Show"') });
		({ snapshot } = await tool("snapshot", { session_id }));
		expect(snapshot).toContain("You typed <secret:password>");
		expect(await refusal("screenshot", { session_id })).toContain(
			"holds a secret",
		);

		// A link off the allowed domain is refused, on the click or on the call
		// after it, whichever its navigation commits before; no call shows it.
		const results = [
			await call("click", {
				session_id,
				ref: refOf(snapshot, 'link "Elsewhere"'),
			}),
		];
		while (results.every(({ isError }) => !isError)) {
			results.push(await call("snapshot", { session_id }));
		}
		const refused = results.at(-1)?.json;
		expect(refused.message).toContain("outside the allowed domains");
		expect(JSON.stringify(results)).not.toContain('"url": "http://localhost');
		expect((await tool("snapshot", { session_id })).url).toBe("about:blank");
		await tool("session_close", { session_id });
	});
});

/**
 * Signing in without the agent seeing a password: from the profile's saved
 * logins, through the browser's own dropdown, and from a password manager's
 * CLI. fixtures/saved-logins is a profile a stock Firefox saved two logins
 * in (alice@example.com and bob@example.com, dummy passwords); each run
 * points them at this server's origin, which logins.json keeps in plain text.
 * Its content-prefs.sqlite zooms 127.0.0.1 to 80%, as a person's profile
 * keeps a zoomed site: with it, every click on the page missed.
 */
describe.runIf(
	prerequisite(
		"CAMOUCORE_MCP_LAUNCHER",
		Boolean(LAUNCHER),
		"the launcher to drive (camoufox or camouwolf), with its browser installed",
	),
)(`camoucore-mcp sign-in on ${LAUNCHER}`, () => {
	const VAULT_PASSWORD = "vault-password-never-shown";
	const SAVED_PASSWORDS = ["fixture-pass-alice", "fixture-pass-bob"];
	let site: http.Server;
	let origin: string;
	let client: Client;
	let scratch: string;

	// A sign-in drawn without a <form>, as Cloudflare's is; the page checks
	// the password itself, so the test never needs to read it back.
	const SIGN_IN = (expected: string[]) => `<!doctype html><title>Sign in</title>
<div><label>Email <input type="email" id="user" autocomplete="username"></label>
<label>Password <input type="password" id="pw" autocomplete="current-password"></label>
<button id="go">Sign in</button></div>
<p>Waiting</p>
<script>
const expected = ${JSON.stringify(expected)};
document.getElementById("go").onclick = () => {
  const ok = expected.includes(document.getElementById("pw").value);
  document.querySelector("p").textContent = document.getElementById("user").value + (ok ? " signed in" : " refused");
};
</script>`;

	beforeAll(async () => {
		site = http.createServer((request, response) => {
			response.setHeader("Content-Type", "text/html");
			response.end(
				request.url === "/vault"
					? SIGN_IN([VAULT_PASSWORD])
					: SIGN_IN(SAVED_PASSWORDS),
			);
		});
		await new Promise<void>((resolve) => site.listen(0, "127.0.0.1", resolve));
		origin = `http://127.0.0.1:${(site.address() as AddressInfo).port}`;
		scratch = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-sign-in-"));

		const profile = path.join(scratch, "profile");
		fs.cpSync(path.join(HERE, "fixtures", "saved-logins"), profile, {
			recursive: true,
		});
		const loginsFile = path.join(profile, "logins.json");
		const logins = JSON.parse(fs.readFileSync(loginsFile, "utf8"));
		for (const login of logins.logins) login.hostname = origin;
		fs.writeFileSync(loginsFile, JSON.stringify(logins));
		// An extension the person installed, which the session must not run.
		fs.mkdirSync(path.join(profile, "extensions"));
		fs.writeFileSync(path.join(profile, "extensions.json"), "{}");

		const vault = path.join(scratch, "vault.mjs");
		fs.writeFileSync(
			vault,
			`#!/usr/bin/env node
const [command, id] = process.argv.slice(2);
if (command === "list") console.log(JSON.stringify([{ id: "1", username: "vera@example.com", urls: [${JSON.stringify(origin)}] }]));
else if (command === "get" && id === "1") console.log(JSON.stringify({ username: "vera@example.com", password: ${JSON.stringify(VAULT_PASSWORD)} }));
else process.exit(1);
`,
			{ mode: 0o755 },
		);

		client = new Client({ name: "test", version: "1.0.0" });
		await client.connect(
			new StdioClientTransport({
				command: process.execPath,
				args: [
					path.join(HERE, "..", "..", "..", "dist", LAUNCHER, "src", "cli.js"),
					"mcp",
					"--profile",
					profile,
					"--password-manager",
					`exec:${vault}`,
				],
				env: process.env as Record<string, string>,
				stderr: "inherit",
			}),
		);
	});

	afterAll(async () => {
		await client?.close();
		site?.close();
		if (scratch) fs.rmSync(scratch, { recursive: true, force: true });
	});

	const call = async (name: string, args: Record<string, unknown> = {}) => {
		const raw: any = await client.callTool(
			{ name, arguments: args },
			undefined,
			{ timeout: 120_000 },
		);
		const text: string = raw.content[0].text;
		for (const secret of [VAULT_PASSWORD, ...SAVED_PASSWORDS]) {
			expect(text).not.toContain(secret);
		}
		const json = JSON.parse(text);
		expect(Boolean(raw.isError), text).toBe(false);
		return json;
	};
	const refOf = (snapshot: string, label: string) => {
		const line = snapshot.split("\n").find((l) => l.includes(label));
		const ref = line?.match(/\[ref=((?:f\d+)?e\d+)\]/)?.[1];
		expect(ref, `${label} in\n${snapshot}`).toBeDefined();
		return ref as string;
	};
	const signIn = async (session_id: string) => {
		const { snapshot } = await call("snapshot", { session_id });
		await call("click", {
			session_id,
			ref: refOf(snapshot, 'button "Sign in"'),
		});
		return (await call("snapshot", { session_id, find: "paragraph" }))
			.snapshot as string;
	};

	it("fills a saved login from the browser's dropdown in a profile session", async () => {
		const { tools } = await client.listTools();
		if (!tools.some((tool) => tool.name === "fill_saved_login")) {
			// Only an engine whose profile keeps its logins where the server can
			// count them offers it.
			expect(LAUNCHER).toBe("camouwolf");
			return;
		}
		const { session_id } = await call("session_open", { profile: true });
		await call("navigate", { session_id, url: `${origin}/` });
		const { snapshot } = await call("snapshot", { session_id });
		const filled = await call("fill_saved_login", {
			session_id,
			ref: refOf(snapshot, 'textbox "Email"'),
			username: "bob@example.com",
		});
		expect(filled).toMatchObject({
			username: "bob@example.com",
			saved_logins: 2,
		});
		expect(await signIn(session_id)).toContain("bob@example.com signed in");
		await call("session_close", { session_id });
	});

	it("signs in from the password manager", async () => {
		const { session_id } = await call("session_open", {});
		await call("navigate", { session_id, url: `${origin}/vault` });
		const { snapshot } = await call("snapshot", { session_id });
		const filled = await call("fill_vault_login", {
			session_id,
			ref: refOf(snapshot, 'textbox "Email"'),
		});
		expect(filled).toEqual({
			filled: refOf(snapshot, 'textbox "Email"'),
			username: "vera@example.com",
			password: "typed",
		});
		expect(await signIn(session_id)).toContain("vera@example.com signed in");
		await call("session_close", { session_id });
	});
});
