/**
 * Each session as a page on this machine that any browser can show, an
 * agent client's browser panel included: frames of the tab the tools act on,
 * taken only while someone watches. It opens a port a page could find by
 * probing localhost, so it runs only when asked for, on a random port, and
 * answers only under a random token and this machine's own host names.
 */
import { randomBytes, timingSafeEqual } from "node:crypto";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { setTimeout as sleep } from "node:timers/promises";

/** A JPEG of the page, or why it cannot be shown. */
export type LiveFrame = { jpeg: Buffer } | { hidden: string };

/**
 * At most this often a frame. Each one is a capture the page's process
 * paints, so the rate stays well below a video's.
 */
const FRAME_MS = 250;

interface Watched {
	capture(): Promise<LiveFrame>;
	viewers: Set<http.ServerResponse>;
	running: boolean;
	ended: boolean;
	/** Why the page is not shown, while it is not; told to each viewer once. */
	hidden?: string;
}

export class LiveView {
	private readonly sessions = new Map<string, Watched>();
	private readonly hosts: Set<string>;

	private constructor(
		private readonly server: http.Server,
		private readonly token: string,
		private readonly title: string,
	) {
		const { port } = server.address() as AddressInfo;
		// A page that rebinds its own host name to 127.0.0.1 still sends that name.
		this.hosts = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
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

	/** Serves session `id`, with `capture` taking each frame. */
	watch(id: string, capture: () => Promise<LiveFrame>): void {
		this.sessions.set(id, {
			capture,
			viewers: new Set(),
			running: false,
			ended: false,
		});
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

	async close(): Promise<void> {
		for (const id of [...this.sessions.keys()]) this.end(id);
		this.server.closeAllConnections();
		await new Promise((resolve) => this.server.close(resolve));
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
				.end(viewer(this.title));
			return;
		}
		response.writeHead(200, {
			"Content-Type": "text/event-stream",
			"Cache-Control": "no-store",
		});
		// Connected now, not at the first frame, which a hidden page may not send.
		response.flushHeaders();
		watched.viewers.add(response);
		request.on("close", () => watched.viewers.delete(response));
		if (watched.hidden) response.write(hiddenEvent(watched.hidden));
		if (!watched.running) void this.run(watched);
	}

	private isToken(token: string): boolean {
		const given = Buffer.from(token);
		const mine = Buffer.from(this.token);
		return given.length === mine.length && timingSafeEqual(given, mine);
	}

	/** Takes frames while anyone watches the session and it is still served. */
	private async run(watched: Watched): Promise<void> {
		watched.running = true;
		while (watched.viewers.size && !watched.ended) {
			const started = Date.now();
			// A capture fails while a navigation replaces the page; the next is of the new one.
			const frame = await watched.capture().catch(() => undefined);
			if (watched.ended) break;
			if (frame && "jpeg" in frame) {
				watched.hidden = undefined;
				const message = `event: frame\ndata: ${frame.jpeg.toString("base64")}\n\n`;
				// A viewer still taking the last frame skips this one; the next replaces it.
				for (const viewer of watched.viewers) {
					if (!viewer.writableNeedDrain) viewer.write(message);
				}
			} else if (frame && frame.hidden !== watched.hidden) {
				// Told once, so never skipped: a viewer that missed it would keep the last frame.
				watched.hidden = frame.hidden;
				for (const viewer of watched.viewers) {
					viewer.write(hiddenEvent(frame.hidden));
				}
			}
			await sleep(Math.max(0, FRAME_MS - (Date.now() - started)));
		}
		watched.running = false;
	}
}

function hiddenEvent(reason: string): string {
	return `event: hidden\ndata: ${reason}\n\n`;
}

/** The viewer: the latest frame, fitted to the window, and the session's state. */
function viewer(title: string): string {
	return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title} live view</title>
<style>
:root {
	color-scheme: light dark;
	--bg: #f4f4f5; --fg: #18181b; --muted: #71717a; --line: #e4e4e7;
	--live: #16a34a; --hidden: #d97706;
}
@media (prefers-color-scheme: dark) {
	:root {
		--bg: #0e0e10; --fg: #f4f4f5; --muted: #a1a1aa; --line: #27272a;
		--live: #22c55e; --hidden: #f59e0b;
	}
}
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body {
	display: flex; flex-direction: column;
	background: var(--bg); color: var(--fg);
	font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
}
header {
	display: flex; align-items: center; justify-content: space-between; gap: 12px;
	flex: none; height: 36px; padding: 0 12px; border-bottom: 1px solid var(--line);
}
.title { font-weight: 600; }
.state { display: flex; align-items: center; gap: 6px; color: var(--muted); }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
body[data-state=live] .dot { background: var(--live); }
body[data-state=hidden] .dot { background: var(--hidden); }
main {
	flex: 1; min-height: 0; padding: 12px;
	display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); place-items: center;
}
main > * { grid-area: 1 / 1; }
img { max-width: 100%; max-height: 100%; border: 1px solid var(--line); border-radius: 4px; }
img:not([src]) { display: none; }
p { max-width: 48em; margin: 0; text-align: center; color: var(--muted); }
</style>
</head>
<body data-state="waiting">
<header>
<span class="title">${title} live view</span>
<span class="state"><span class="dot"></span><span id="state">Connecting</span></span>
</header>
<main>
<img alt="The session's page">
<p id="note">Waiting for the first frame.</p>
</main>
<script>
const image = document.querySelector("img");
const state = document.getElementById("state");
const note = document.getElementById("note");
function show(kind, label, text) {
	document.body.dataset.state = kind;
	state.textContent = label;
	note.textContent = text || "";
	note.hidden = !text;
	if (kind !== "live") image.removeAttribute("src");
}
const events = new EventSource(location.pathname + "/events");
events.addEventListener("frame", (event) => {
	image.src = "data:image/jpeg;base64," + event.data;
	show("live", "Live");
});
events.addEventListener("hidden", (event) => show("hidden", "Hidden", event.data));
events.addEventListener("closed", () => {
	events.close();
	show("closed", "Closed", "The session is closed.");
});
events.addEventListener("error", () => {
	if (events.readyState !== EventSource.CLOSED) {
		show("waiting", "Reconnecting", "The server is not answering.");
	}
});
</script>
</body>
</html>
`;
}
