/**
 * Playwright server mode: a launcher's browser, served over a websocket endpoint.
 *
 * TypeScript twin of python/core/src/launcher/server.py. Python has to shell
 * out to the Node runtime bundled with its Playwright driver (and hand it a
 * base64 config frame over stdin, via launchServer.js) because there is no
 * Python binding for BrowserServer. Here we already are that runtime, so this
 * calls playwright-core's launchServer() directly with the same options Python
 * would send: launchOptions() with every top-level key camelCased.
 */

import {
	type Browser,
	type BrowserServer,
	type BrowserType,
	chromium,
	firefox,
} from "playwright-core";
import { withUnpinnedLaunch } from "../cpu_affinity.js";
import { ValueError } from "../exceptions.js";
import type { Engine, Product } from "../product.js";
import type { VirtualDisplay } from "../virtdisplay.js";

/** snake_case -> camelCase, as server.camel_case does in Python. */
export function camelCase(snake: string): string {
	if (snake.length < 2) return snake;
	const parts = snake.toLowerCase().split("_");
	const joined = parts
		.map((x) => (x ? x[0].toUpperCase() + x.slice(1) : ""))
		.join("");
	return (
		(snake[0] === "_" ? "_" : "") + joined[0].toLowerCase() + joined.slice(1)
	);
}

/**
 * Convert a dictionary's keys to camelCase (server.to_camel_case_dict). Keys
 * without an underscore are already JS names and are kept as they are.
 */
export function toCamelCaseDict(
	data: Record<string, any>,
): Record<string, any> {
	const out: Record<string, any> = {};
	for (const [key, value] of Object.entries(data)) {
		out[key.includes("_") ? camelCase(key) : key] = value;
	}
	return out;
}

/** The Playwright browser type that drives `engine`. */
export function browserType(engine: Engine): BrowserType {
	return { firefox, chromium }[engine.name];
}

/** The options launchServer() reads itself; the rest go to the launcher's launchOptions(). */
export interface ServerOptions {
	headless?: unknown;
	debug?: boolean | null;
	persistent_context?: unknown;
	user_data_dir?: unknown;
	humanize?: unknown;
}

/** The launcher's own modules launchServer() calls. */
export interface ServerHooks<Options extends ServerOptions> {
	/** utils.launchOptions. */
	launchOptions: (
		options: Omit<Options, "headless"> & { headless: any },
	) => Promise<Record<string, any>>;
	/** utils.startVirtualDisplay. */
	startVirtualDisplay: (
		headless: Options["headless"],
		debug: Options["debug"],
		options: Omit<Options, "headless">,
	) => Promise<[VirtualDisplay | null, unknown]>;
	/** humanize.drivenChannels. */
	drivenChannels: (humanize: unknown) => readonly unknown[];
	/** gpudisplay.GpuDisplay and proveGpu. */
	GpuDisplay: abstract new (
		...args: any[]
	) => VirtualDisplay;
	proveGpu: (browser: Browser, display: any) => Promise<void>;
	/** What the launcher says about the display it started, once the launch
	 * options name the build (a deprecation warning). */
	checkDisplay?: (
		display: VirtualDisplay | null,
		config: Record<string, any>,
	) => void;
	/** What the launch options opened beside the browser and the server holds
	 * while it serves (a lease), taken once the options are built: an object
	 * with release(), or null. Released when the server closes, or when it
	 * fails to start. */
	claim?: (
		config: Record<string, any>,
		display: VirtualDisplay | null,
	) => Promise<{ release(reason?: string): unknown } | null>;
}

/** A launcher's launchServer(), bound to its Product and its own modules. */
export class Server<Options extends ServerOptions> {
	constructor(
		readonly product: Product,
		readonly hooks: ServerHooks<Options>,
	) {}

	/**
	 * Launch a Playwright server. Takes the same options as the launcher's
	 * browser class.
	 *
	 * Note: persistent contexts are not servable. Playwright's `launchServer`
	 * routes through `BrowserType.launch()`, and its `PlaywrightServer` only
	 * accepts a pre-launched Browser -- there is no way to expose a persistent
	 * BrowserContext over a websocket endpoint. Reject those options up front
	 * rather than accepting them and silently launching a throwaway profile.
	 */
	launchServer = async (
		{ headless, ...options }: Options = {} as Options,
	): Promise<BrowserServer> => {
		const rest = options as Omit<Options, "headless"> & ServerOptions;
		for (const unsupported of [
			"persistent_context",
			"user_data_dir",
		] as const) {
			if (rest[unsupported]) {
				throw new ValueError(
					`launch_server() does not support '${unsupported}': Playwright cannot ` +
						"serve a persistent context over a websocket endpoint. Use " +
						`${this.product.title}(persistent_context=True, ...) in-process instead.`,
				);
			}
			delete rest[unsupported];
		}

		if (this.hooks.drivenChannels(rest.humanize).length)
			throw new ValueError(
				"launch_server() cannot run humanize engines: they run in the process that drives " +
					"the page. Serve without humanize, and on the client call " +
					"attach(browser, humanize, os) on the connected browser.",
			);

		const [virtualDisplay, headlessBool] = await this.hooks.startVirtualDisplay(
			headless,
			rest.debug,
			rest,
		);

		const type = browserType(this.product.engine);
		let held: { release(reason?: string): unknown } | null = null;
		try {
			const config = await this.hooks.launchOptions({
				...rest,
				headless: headlessBool,
			});
			this.hooks.checkDisplay?.(virtualDisplay, config);
			held = (await this.hooks.claim?.(config, virtualDisplay)) ?? null;
			// The server's browser is spawned from this process too, so it must not
			// start inside another launch's CPU pin.
			const server = await withUnpinnedLaunch(() =>
				type.launchServer(toCamelCaseDict(config)),
			);
			if (held) {
				// A browser that goes away by itself still releases; a caller that
				// closes the server gets a close() that resolves only once the
				// release has gone out, so it may exit straight after. release()
				// is called twice then, and answers both from one request.
				const claimed = held;
				const release = async () => {
					try {
						await claimed.release();
					} catch {
						// What holds it has already said why; the server is closed.
					}
				};
				server.on("close", () => void release());
				for (const stop of ["close", "kill"] as const) {
					const stopServer = server[stop].bind(server);
					server[stop] = async () => {
						try {
							await stopServer();
						} finally {
							await release();
						}
					};
				}
			}

			if (virtualDisplay) {
				// BrowserServer has no "disconnected" event; "close" fires on shutdown.
				const display = virtualDisplay;
				server.on("close", () => display.kill());
			}
			if (virtualDisplay instanceof this.hooks.GpuDisplay) {
				try {
					const browser = await type.connect(server.wsEndpoint());
					try {
						await this.hooks.proveGpu(browser, virtualDisplay);
					} finally {
						await browser.close();
					}
				} catch (error) {
					await server.close();
					throw error;
				}
			}

			return server;
		} catch (error) {
			virtualDisplay?.kill();
			await held?.release("error");
			throw error;
		}
	};
}
