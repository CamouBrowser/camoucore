/**
 * Each session as a page on this machine that any browser can show, an
 * agent client's browser panel included: frames of the tab the tools act on,
 * taken only while someone watches, with its URL and the agent's pointer. It
 * opens a port a page could find by probing localhost, so it runs only when
 * asked for, on a random port, and answers only under a random token and this
 * machine's own host names.
 */
import { randomBytes, timingSafeEqual } from "node:crypto";
import { once } from "node:events";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { setTimeout as sleep } from "node:timers/promises";

/** A JPEG of the page, or why it cannot be shown. */
export type LiveFrame = { jpeg: Buffer } | { hidden: string };

/** A look at a session's page. */
export interface Sight {
	/**
	 * The URL of what the viewer is shown, as the agent is shown it; none when
	 * this look did not read it.
	 */
	url?: string | undefined;
	/** A new frame of it, or why it cannot be shown; none when nothing is new. */
	frame?: LiveFrame | undefined;
}

/** Looks at a session's page. Once `signal` aborts, nobody waits for the look. */
export type Capture = (signal: AbortSignal) => Promise<Sight>;

/** A point on the page, in the CSS pixels of its frames. */
export interface Point {
	x: number;
	y: number;
}

/** What a session shows. */
export interface Source {
	/** Starts a run of looks: each run compares frames only with its own. */
	start(): Capture;
	/** Where the agent's pointer is; null while that is not known. */
	pointer(): Point | null;
}

/** At most this often a frame: each is a capture the page's process paints. */
const FRAME_MS = 250;

/**
 * The pointer, read this often: a humanized move is many small steps, and the
 * viewer glides between the reads. A read is of this process's own state.
 */
const POINTER_MS = 33;

/**
 * The share of the time the frames may take. The checks around a frame run
 * in the page's process, so on a page that is slow to read, frames come
 * less often rather than keeping that process busy.
 */
const BUSY_SHARE = 0.25;

/**
 * How long a page may answer no look before its viewers are told, and the look
 * under way is given up: one that has crashed or hangs would otherwise stay
 * shown as live.
 */
const STALL_MS = 5000;

/**
 * How long a shutdown lets viewers take their last message. Then it cuts off
 * what would hold it open, on Node 20 and 22 even a connection a browser
 * opened ahead and never used.
 */
const CLOSE_MS = 1000;

interface Watched {
	source: Source;
	/** Each viewer's event stream. */
	viewers: Set<http.ServerResponse>;
	/** Those still taking an earlier frame when the last one was shown. */
	behind: Set<http.ServerResponse>;
	/** Taking frames, and reading the pointer: each only while anyone watches. */
	filming: boolean;
	tracking: boolean;
	ended: boolean;
	/**
	 * For a viewer that arrives: the last frame shown, while the page is not
	 * hidden, or why it is hidden. Not the frame from before: it may show a
	 * value the session has since learned is a password.
	 */
	frame?: string | undefined;
	hidden?: string | undefined;
	/** The URL last sent. */
	url?: string | undefined;
	/** The pointer last sent, as `x y`, or empty when it is not known. */
	pointer?: string | undefined;
}

export class LiveView {
	private readonly sessions = new Map<string, Watched>();
	private readonly hosts: Set<string>;
	private readonly page: string;

	private constructor(
		private readonly server: http.Server,
		private readonly token: string,
		title: string,
	) {
		const { port } = server.address() as AddressInfo;
		// A page that rebinds its own host name to 127.0.0.1 still sends that name.
		this.hosts = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
		this.page = viewerPage(title);
	}

	/** Listens on 127.0.0.1, on a port the system picks. */
	static async start(title: string): Promise<LiveView> {
		const server = http.createServer();
		await new Promise<void>((resolve, reject) => {
			server.once("error", reject);
			server.listen(0, "127.0.0.1", resolve);
		});
		const view = new LiveView(
			server,
			randomBytes(32).toString("base64url"),
			title,
		);
		server.on("request", (request, response) => view.serve(request, response));
		return view;
	}

	/** The page that shows session `id`. */
	url(id: string): string {
		const { port } = this.server.address() as AddressInfo;
		return `http://127.0.0.1:${port}/${this.token}/${id}`;
	}

	/** Serves session `id`, from `source` while it is watched. */
	watch(id: string, source: Source): void {
		this.sessions.set(id, {
			source,
			viewers: new Set(),
			behind: new Set(),
			filming: false,
			tracking: false,
			ended: false,
		});
	}

	/** Shows the viewers of session `id` a press where the pointer is. */
	press(id: string): void {
		const watched = this.sessions.get(id);
		if (!watched?.tracking) return;
		this.point(watched);
		if (!watched.pointer) return;
		for (const viewer of watched.viewers)
			viewer.write("event: press\ndata:\n\n");
	}

	/** Tells every viewer of session `id` it has closed, and stops serving it. */
	end(id: string): void {
		const watched = this.sessions.get(id);
		if (!watched) return;
		this.sessions.delete(id);
		watched.ended = true;
		for (const viewer of watched.viewers) {
			viewer.end("event: closed\ndata:\n\n");
		}
	}

	/** Ends every session's viewers, and stops listening. */
	async close(): Promise<void> {
		for (const id of [...this.sessions.keys()]) this.end(id);
		const closed = new Promise((resolve) => this.server.close(resolve));
		const cutOff = setTimeout(
			() => this.server.closeAllConnections(),
			CLOSE_MS,
		);
		await closed;
		clearTimeout(cutOff);
	}

	private serve(
		request: http.IncomingMessage,
		response: http.ServerResponse,
	): void {
		const [root, token, id, events, ...rest] = (request.url ?? "").split("/");
		const watched = this.sessions.get(id ?? "");
		if (
			request.method !== "GET" ||
			!this.hosts.has(request.headers.host ?? "") ||
			root !== "" ||
			!this.isToken(token ?? "") ||
			!watched ||
			rest.length ||
			(events !== undefined && events !== "events")
		) {
			response.writeHead(404).end();
			return;
		}
		if (events === undefined) {
			response
				.writeHead(200, {
					"Content-Type": "text/html; charset=utf-8",
					"Cache-Control": "no-store",
					"Referrer-Policy": "no-referrer",
					"X-Content-Type-Options": "nosniff",
					"Content-Security-Policy":
						"default-src 'none'; img-src data:; style-src 'unsafe-inline'; " +
						"script-src 'unsafe-inline'; connect-src 'self'",
				})
				.end(this.page);
			return;
		}
		// Not compressed: it never leaves this machine, and compressing a frame
		// takes far longer than sending it.
		response.writeHead(200, {
			"Content-Type": "text/event-stream",
			"Cache-Control": "no-store",
			// The stream is the connection's last response, so a close lets it finish.
			Connection: "close",
		});
		// Connected now, not at the first frame, which a hidden page may not send.
		response.flushHeaders();
		watched.viewers.add(response);
		response.on("close", () => {
			watched.viewers.delete(response);
			watched.behind.delete(response);
		});
		// The page may not change again, so no later frame would make up for it.
		response.on("drain", () => {
			if (!watched.behind.delete(response) || watched.ended) return;
			if (watched.frame) response.write(watched.frame);
		});
		if (watched.url !== undefined) response.write(urlEvent(watched.url));
		if (watched.frame) response.write(watched.frame);
		if (watched.hidden) response.write(hiddenEvent(watched.hidden));
		if (watched.pointer) response.write(pointerEvent(watched.pointer));
		if (!watched.filming) void this.film(watched);
		if (!watched.tracking) void this.track(watched);
	}

	private isToken(token: string): boolean {
		const given = Buffer.from(token);
		const mine = Buffer.from(this.token);
		return given.length === mine.length && timingSafeEqual(given, mine);
	}

	private watching(watched: Watched): boolean {
		return watched.viewers.size > 0 && !watched.ended;
	}

	/** Takes frames while anyone watches the session and it is still served. */
	private async film(watched: Watched): Promise<void> {
		watched.filming = true;
		let capture = watched.source.start();
		let look = new AbortController();
		/** Runs from the start of the first look not answered until one is. */
		let stalled: NodeJS.Timeout | undefined;
		const giveUp = () => {
			// It may never end: a read of a tab that hangs, with the agent on another.
			look.abort();
			if (watched.ended) return;
			this.show(watched, { frame: { hidden: "The page is not answering." } });
			// A new run, whose first frame is sent even if the page looks the same.
			capture = watched.source.start();
		};
		let last = 0;
		while (this.watching(watched)) {
			const started = Date.now();
			stalled ??= setInterval(giveUp, STALL_MS);
			look = new AbortController();
			// A capture fails while a navigation replaces the page; the next is of the new one.
			const sight = await Promise.race([
				capture(look.signal).catch(() => undefined),
				once(look.signal, "abort").then(() => undefined),
			]);
			if (watched.ended) break;
			let rest = FRAME_MS;
			// Only an answer says how long a look takes: one the page did not
			// answer would put off the look that shows it does again.
			if (sight) {
				clearInterval(stalled);
				stalled = undefined;
				this.show(watched, sight);
				const busy = Date.now() - started;
				// By the quicker of the last two: one look alone may have been held up,
				// by a page that blocked or a browser still starting.
				rest = Math.max(
					FRAME_MS - busy,
					Math.min(busy, last) * (1 / BUSY_SHARE - 1),
				);
				last = busy;
			}
			await sleep(rest);
		}
		clearInterval(stalled);
		watched.filming = false;
		// The next run starts afresh: what a viewer then sees comes from it.
		watched.frame = undefined;
		watched.hidden = undefined;
		watched.url = undefined;
	}

	private show(watched: Watched, { url, frame }: Sight): void {
		if (url !== undefined && url !== watched.url) {
			watched.url = url;
			// Small, so never skipped: a viewer that missed it would name the last page.
			for (const viewer of watched.viewers) viewer.write(urlEvent(url));
		}
		if (frame && "jpeg" in frame) {
			watched.hidden = undefined;
			watched.frame = `event: frame\ndata: ${frame.jpeg.toString("base64")}\n\n`;
			// A viewer still taking an earlier frame skips this one, and gets the
			// last there is once it has that.
			for (const viewer of watched.viewers) {
				if (viewer.writableNeedDrain) watched.behind.add(viewer);
				else viewer.write(watched.frame);
			}
		} else if (frame && frame.hidden !== watched.hidden) {
			// Told once, so never skipped: a viewer that missed it would keep the last frame.
			watched.hidden = frame.hidden;
			watched.frame = undefined;
			for (const viewer of watched.viewers) {
				viewer.write(hiddenEvent(frame.hidden));
			}
		}
	}

	/**
	 * Sends where the agent's pointer is while anyone watches, the page hidden
	 * or not: it is the agent's own input, not the page's.
	 */
	private async track(watched: Watched): Promise<void> {
		watched.tracking = true;
		while (this.watching(watched)) {
			this.point(watched);
			await sleep(POINTER_MS);
		}
		watched.tracking = false;
		watched.pointer = undefined;
	}

	/** Sends the pointer when it has moved since it was last sent. */
	private point(watched: Watched): void {
		const at = watched.source.pointer();
		const pointer = at ? `${at.x} ${at.y}` : "";
		if (pointer === (watched.pointer ?? "")) return;
		watched.pointer = pointer;
		// Small, so never skipped: a viewer that missed the last would show it elsewhere.
		for (const viewer of watched.viewers) viewer.write(pointerEvent(pointer));
	}
}

function hiddenEvent(reason: string): string {
	return `event: hidden\ndata: ${reason}\n\n`;
}

function urlEvent(url: string): string {
	return `event: url\ndata: ${url}\n\n`;
}

function pointerEvent(pointer: string): string {
	return `event: pointer\ndata: ${pointer}\n\n`;
}

/**
 * The viewer: the latest frame, fitted to the window at the page's own shape,
 * its URL, the agent's pointer and presses, and the session's state.
 */
function viewerPage(title: string): string {
	return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title} live view</title>
<style>
:root {
	color-scheme: light dark;
	--bg: #f4f4f5; --fg: #18181b; --muted: #71717a; --line: #e4e4e7; --field: #e4e4e7;
	--live: #16a34a; --hidden: #d97706; --note: #ffffff; --press: #2563eb;
}
@media (prefers-color-scheme: dark) {
	:root {
		--bg: #0e0e10; --fg: #f4f4f5; --muted: #a1a1aa; --line: #27272a; --field: #1c1c1f;
		--live: #22c55e; --hidden: #f59e0b; --note: #1c1c1f; --press: #60a5fa;
	}
}
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body {
	display: flex; flex-direction: column;
	background: var(--bg); color: var(--fg);
	font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
}
/*
 * The URL in the middle of the header, whatever the state says. The state is
 * by the title: a client that floats this page draws its own button over the
 * right-hand corner.
 */
header {
	display: grid; grid-template-columns: 1fr minmax(0, max-content) 1fr; align-items: center; gap: 12px;
	flex: none; height: 36px; padding: 0 12px; border-bottom: 1px solid var(--line);
}
.name { display: flex; align-items: center; gap: 6px; color: var(--muted); white-space: nowrap; }
.title { margin-right: 6px; color: var(--fg); font-weight: 600; }
#url {
	grid-column: 2; max-width: 720px;
	padding: 2px 10px; border-radius: 6px; background: var(--field); color: var(--muted);
	overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* In a narrow panel the URL has the title's room: the tab names the page already. */
@media (max-width: 480px) {
	header { grid-template-columns: auto minmax(0, 1fr); }
	.title { display: none; }
	#url { justify-self: start; max-width: 100%; }
}
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
body[data-state=live] .dot { background: var(--live); }
body[data-state=hidden] .dot { background: var(--hidden); }
/* The page at its own shape, as large as fits, under the header as a browser's page is under its toolbar. */
main {
	flex: 1; min-height: 0; padding: 12px; container-type: size;
	display: grid; justify-items: center; align-items: start;
}
.screen {
	--ratio: 1.6; --page-width: 1280;
	position: relative; display: grid; place-items: center; overflow: hidden; container-type: inline-size;
	width: min(100cqw, 100cqh * var(--ratio)); aspect-ratio: var(--ratio);
	border-radius: 4px; box-shadow: 0 0 0 1px var(--line);
}
.screen > img, .screen > p { grid-area: 1 / 1; }
img { display: block; width: 100%; height: 100%; transition: opacity 0.3s, filter 0.3s, transform 0.3s; }
img:not([src]) { visibility: hidden; }
/* Out of date: the last frame shown, too faded to read, under the reason; enlarged so the blur's soft edges are cut off. */
body:not([data-state=live]) img { opacity: 0.35; filter: blur(8px) grayscale(1); transform: scale(1.05); }
/* Positioned, so it is drawn over the faded frame, which its opacity draws late. */
p {
	position: relative; max-width: min(48em, calc(100% - 24px)); margin: 0; padding: 8px 14px;
	border-radius: 8px; text-align: center; background: var(--note); box-shadow: 0 1px 4px rgb(0 0 0 / 0.25);
}
/* Its tip is the point. It glides between reads, which come every few hundredths of a second. */
#pointer {
	position: absolute; left: 0; top: 0; margin: -1px 0 0 -1px; line-height: 0; pointer-events: none;
	filter: drop-shadow(0 1px 1px rgb(0 0 0 / 0.4)); transition: left 50ms linear, top 50ms linear;
}
/* At the frame's scale, as in a recording of the screen, but never too small to see. */
#pointer svg { display: block; width: auto; height: clamp(14px, 2200cqw / var(--page-width), 22px); }
body[data-state=waiting] #pointer, body[data-state=closed] #pointer { visibility: hidden; }
.press {
	position: absolute; width: 26px; height: 26px; margin: -13px 0 0 -13px; pointer-events: none;
	border: 2px solid var(--press); border-radius: 50%; animation: press 0.5s ease-out forwards;
}
@keyframes press { from { transform: scale(0.4); opacity: 1; } to { transform: scale(1.5); opacity: 0; } }
</style>
</head>
<body data-state="waiting">
<header>
<div class="name"><span class="title">${title} live view</span><span class="dot"></span><span id="state">Connecting</span></div>
<span id="url" hidden></span>
</header>
<main>
<div class="screen">
<img alt="The session's page">
<p id="note">Waiting for the first frame.</p>
<div id="pointer" hidden><svg width="15" height="22" viewBox="0 0 15 22" aria-hidden="true"><path d="M1 1v16.5l4.2-3.9 3 6.8 2.6-1.1-2.9-6.7h5.5z" fill="#fff" stroke="#000" stroke-width="1.2" stroke-linejoin="round"/></svg></div>
</div>
</main>
<script>
const screen = document.querySelector(".screen");
const image = screen.querySelector("img");
const pointer = document.getElementById("pointer");
const address = document.getElementById("url");
const state = document.getElementById("state");
const note = document.getElementById("note");
let at = null;
function show(kind, label, text) {
	document.body.dataset.state = kind;
	state.textContent = label;
	note.textContent = text || "";
	note.hidden = !text;
}
/** Placed as a share of the frame, so it stays on its point however the frame is fitted. */
function place() {
	const { naturalWidth: width, naturalHeight: height } = image;
	pointer.hidden = !at || !width;
	if (pointer.hidden) return;
	pointer.style.left = (at[0] / width) * 100 + "%";
	pointer.style.top = (at[1] / height) * 100 + "%";
}
image.addEventListener("load", () => {
	screen.style.setProperty("--ratio", image.naturalWidth / image.naturalHeight);
	screen.style.setProperty("--page-width", image.naturalWidth);
	place();
});
const events = new EventSource(location.pathname + "/events");
events.addEventListener("url", (event) => {
	address.textContent = event.data;
	address.title = event.data;
	address.hidden = !event.data;
});
events.addEventListener("frame", (event) => {
	image.src = "data:image/jpeg;base64," + event.data;
	show("live", "Live");
});
events.addEventListener("hidden", (event) => show("hidden", "Paused", event.data));
events.addEventListener("pointer", (event) => {
	at = event.data ? event.data.split(" ").map(Number) : null;
	place();
});
events.addEventListener("press", () => {
	if (pointer.hidden) return;
	const ring = document.createElement("div");
	ring.className = "press";
	ring.style.left = pointer.style.left;
	ring.style.top = pointer.style.top;
	ring.addEventListener("animationend", () => ring.remove());
	pointer.before(ring);
});
function closed() {
	events.close();
	show("closed", "Closed", "The session is closed.");
}
events.addEventListener("closed", closed);
events.addEventListener("error", () => {
	// Refused, not cut off: the session ended while this page was reconnecting.
	if (events.readyState === EventSource.CLOSED) closed();
	else show("waiting", "Reconnecting", "The server is not answering.");
});
</script>
</body>
</html>
`;
}
