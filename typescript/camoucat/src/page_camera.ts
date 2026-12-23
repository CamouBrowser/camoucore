/**
 * A page's camera, controlled while the browser runs: a video for it to play,
 * and whether the page may use it. The TS twin of page_camera.py.
 *
 * Camoucat Pro only. The browser (TargetRegistry.js) takes the setting out of
 * the page's init scripts before any of them reach the page. It connects to the
 * page's CameraFeed only while the page has the camera on, says what size it
 * wants, and reads a YUV4MPEG2 stream, then the line "END" when the video is
 * over. ffmpeg decodes, so nothing is decoded for a camera nobody opened.
 */
import { type ChildProcess, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as net from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import type { Browser, BrowserContext, Page } from "playwright-core";

import { ValueError } from "./exceptions.js";
import { buildFile } from "./pkgman.js";
import { PRODUCT } from "./product.js";

// What the build's launch.json names under "features".
const FEATURE = "camera";
const PROBE_TIMEOUT_MS = 30_000;
const RESTART_MS = 100;
const REQUEST = /^(\d+)x(\d+)@(\d+)\n/;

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

/**
 * One page's camera. Until a method is called it is as the browser has it: the
 * page's request raises Firefox's permission prompt.
 */
export class Camera {
	readonly #page: Page;
	#feed: CameraFeed | null = null;

	constructor(page: Page) {
		this.#page = page;
		page.on("close", () => this.#drop());
	}

	/**
	 * Allow the camera and have it play `video`: a file, or the URL of a stream
	 * ffmpeg reads. It starts when the page turns the camera on, from the
	 * beginning each time. When it is over the page's track ends and the camera
	 * is off again, back to the prompt. `loop` repeats a file until stop().
	 * While the page is watching one video, another one replaces it in place.
	 */
	async play(
		video: string,
		{ loop = false }: { loop?: boolean } = {},
	): Promise<void> {
		const source = input(video, loop);
		const ffmpeg = ffmpegPath();
		await probe(ffmpeg, video);
		if (!this.#feed?.change(source)) {
			this.#drop();
			this.#feed = await CameraFeed.listen(ffmpeg, source);
		}
		await this.#send("allow", this.#feed.address);
	}

	/** Take the video away: the page's track ends, and the camera is back to the prompt. */
	async stop(): Promise<void> {
		this.#drop();
		await this.#send("ask");
	}

	/** Let the page use the camera without a prompt. A video being played goes on. */
	async allow(): Promise<void> {
		const feed = this.#feed;
		await this.#send("allow", feed && !feed.over ? feed.address : "");
	}

	/** Refuse the page the camera, and stop it if it is on. */
	async block(): Promise<void> {
		this.#drop();
		await this.#send("block");
	}

	#drop(): void {
		this.#feed?.close();
		this.#feed = null;
	}

	async #send(access: "allow" | "block" | "ask", video = ""): Promise<void> {
		// The id makes a repeated setting a new one: the browser may have ended the last.
		const setting = JSON.stringify({ access, video, id: ++ids });
		await this.#page.addInitScript({
			content: `camoucatCamera: (${setting});`,
		});
	}
}

function ffmpegPath(): string {
	const named = PRODUCT.getenv("FFMPEG") || "ffmpeg";
	const file =
		process.platform === "win32" && !path.extname(named)
			? `${named}.exe`
			: named;
	const candidates = /[\\/]/.test(file)
		? [file]
		: (process.env.PATH ?? "")
				.split(path.delimiter)
				.filter(Boolean)
				.map((dir) => path.join(dir, file));
	for (const candidate of candidates) {
		try {
			fs.accessSync(candidate, fs.constants.X_OK);
			if (fs.statSync(candidate).isFile()) return candidate;
		} catch {}
	}
	throw new ValueError(
		`A camera video needs ffmpeg, and ${named} was not found: ` +
			`install it, or name it in ${PRODUCT.envVar("FFMPEG")}.`,
	);
}

const isUrl = (video: string): boolean => video.includes("://");

/** ffmpeg's input arguments. */
function input(video: unknown, loop = false): string[] {
	if (typeof video !== "string" || !video)
		throw new TypeError(`A camera video is a path or a URL, not ${video}`);
	if (isUrl(video)) return ["-i", video];
	const file = path.resolve(video.replace(/^~(?=$|[\\/])/, os.homedir()));
	if (!fs.statSync(file, { throwIfNoEntry: false })?.isFile())
		throw new ValueError(`Camera video: ${file} is not a file`);
	// "file:", so that a colon in the name is not read as a protocol.
	return [...(loop ? ["-stream_loop", "-1"] : []), "-i", `file:${file}`];
}

/** Throw unless ffmpeg decodes a frame of the file. A stream is not opened
 * before a page asks for it: its source may take one reader, or not be up yet. */
async function probe(ffmpeg: string, video: string): Promise<void> {
	if (isUrl(video)) return;
	const child = spawn(
		ffmpeg,
		[
			...["-nostdin", "-v", "error", "-xerror", ...input(video)],
			...["-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"],
		],
		{ stdio: ["ignore", "ignore", "pipe"], timeout: PROBE_TIMEOUT_MS },
	);
	const { code, said } = await ended(child);
	if (code !== 0)
		throw new ValueError(`Camera video: ffmpeg cannot play ${video}: ${said}`);
}

/** How ffmpeg ended, and what it said. */
function ended(
	child: ChildProcess,
): Promise<{ code: number | null; said: string }> {
	let said = "";
	child.stderr?.on("data", (chunk: Buffer) => {
		said = (said + chunk.toString()).slice(-4096);
	});
	return new Promise((resolve, reject) => {
		child.once("error", reject);
		child.once("close", (code) =>
			// Without the addresses ffmpeg names its contexts by, which differ on every run.
			resolve({ code, said: said.replace(/ @ 0x[0-9a-f]+/g, "").trim() }),
		);
	});
}

/** ffmpeg's arguments for a camera that asked for `width`x`height` at `rate`. */
export function command(
	source: readonly string[],
	[width, height, rate]: readonly number[],
): string[] {
	// The picture fills the frame, cropped where its shape differs, in the
	// colours a camera's I420 has: BT.601, limited range.
	const filters =
		`fps=${rate},scale=${width}:${height}:force_original_aspect_ratio=increase` +
		`:out_color_matrix=bt601:out_range=tv,crop=${width}:${height},setsar=1,format=yuv420p`;
	return [
		...["-nostdin", "-v", "error", ...source],
		...["-map", "0:v:0", "-vf", filters, "-f", "yuv4mpegpipe", "-"],
	];
}

/** Listens for the browser, and answers each connection with the video. */
export class CameraFeed {
	readonly address: string;
	/** The video was played to its end: the browser has turned the camera off. */
	over = false;
	readonly #ffmpeg: string;
	readonly #server: net.Server;
	readonly #directory: string | null;
	readonly #connections = new Set<net.Socket>();
	readonly #atExit = () => this.close();
	#source: readonly string[];
	#reported: string | null = null;

	static async listen(
		ffmpeg: string,
		source: readonly string[],
	): Promise<CameraFeed> {
		const feed = new CameraFeed(ffmpeg, source);
		await new Promise<void>((resolve, reject) => {
			feed.#server.once("error", reject);
			feed.#server.listen(feed.address, resolve);
		});
		// The browser keeps the process alive while it runs, not the feed.
		feed.#server.unref();
		return feed;
	}

	private constructor(ffmpeg: string, source: readonly string[]) {
		this.#ffmpeg = ffmpeg;
		this.#source = source;
		if (process.platform === "win32") {
			this.#directory = null;
			this.address = `\\\\.\\pipe\\${PRODUCT.name}-camera-${randomBytes(16).toString("hex")}`;
		} else {
			// The directory is this user's only.
			this.#directory = fs.mkdtempSync(
				path.join(os.tmpdir(), `${PRODUCT.name}-camera-`),
			);
			this.address = path.join(this.#directory, "s");
		}
		this.#server = net.createServer((socket) => this.#accept(socket));
		process.once("exit", this.#atExit);
	}

	/** Play another video from now on. False when the last one is over. */
	change(source: readonly string[]): boolean {
		if (this.over) return false;
		this.#source = source;
		// The browser connects again for it.
		for (const socket of this.#connections) socket.destroy();
		return true;
	}

	close(): void {
		process.removeListener("exit", this.#atExit);
		for (const socket of this.#connections) socket.destroy();
		this.#server.close();
		if (this.#directory)
			fs.rmSync(this.#directory, { recursive: true, force: true });
	}

	#accept(socket: net.Socket): void {
		this.#connections.add(socket);
		socket.unref();
		socket.on("error", () => {}); // The page turned the camera off.
		socket.once("close", () => this.#connections.delete(socket));
		let request = "";
		const onData = (chunk: Buffer) => {
			request += chunk.toString("latin1");
			const mode = REQUEST.exec(request);
			if (mode) {
				socket.off("data", onData);
				// Read on, to see the browser leave.
				socket.resume();
				void this.#serve(socket, mode.slice(1).map(Number));
			} else if (request.length > 64) socket.destroy();
		};
		socket.on("data", onData);
	}

	async #serve(socket: net.Socket, mode: readonly number[]): Promise<void> {
		const child = spawn(this.#ffmpeg, command(this.#source, mode), {
			stdio: ["ignore", "pipe", "pipe"],
		});
		child.unref();
		for (const stream of [child.stdout, child.stderr])
			(stream as unknown as { unref(): void }).unref();
		socket.once("close", () => child.kill("SIGKILL"));
		child.stdout.pipe(socket, { end: false });
		let result: { code: number | null; said: string };
		try {
			result = await ended(child);
		} catch (error) {
			result = { code: null, said: (error as Error).message };
		}
		if (socket.destroyed) return;
		if (result.code === 0) {
			this.over = true;
			socket.end("END\n");
			return;
		}
		if (result.said !== this.#reported) {
			this.#reported = result.said;
			console.warn(
				`Camera video: ffmpeg stopped, and will be started again: ${result.said}`,
			);
		}
		setTimeout(() => socket.destroy(), RESTART_MS).unref();
	}
}
