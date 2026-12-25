/**
 * Playwright server mode: this launcher's binding of
 * core/src/launcher/server.ts. TypeScript twin of python/camoucat/src/server.py.
 */

import type { BrowserServer } from "playwright-core";
import { Server } from "../../core/src/launcher/server.js";
import { GpuDisplay, proveGpu } from "./gpudisplay.js";
import { drivenChannels } from "./humanize.js";
import { claim } from "./pro.js";
import { PRODUCT } from "./product.js";
import { ValueError } from "./pycompat.js";
import {
	type GpuDisplayOptions,
	type Headless,
	type LaunchOptions,
	launchOptions,
	startVirtualDisplay,
	warnIfVirtualDisplayDeprecated,
} from "./utils.js";

export {
	camelCase,
	Server,
	toCamelCaseDict,
} from "../../core/src/launcher/server.js";

export interface LaunchServerOptions
	extends Omit<LaunchOptions, "headless">,
		GpuDisplayOptions {
	/** Port to listen on. Defaults to a random free port. */
	port?: number;
	/** Path of the websocket endpoint. Defaults to a random path. */
	ws_path?: string;
	/** Whether to run the browser headless. `"virtual"` spawns an Xvfb display,
	 * `"virtual-gpu"` a headless Xorg server bound to one GPU. Both are
	 * deprecated in favor of `true`. */
	headless?: Headless;
}

export const SERVER = new Server<LaunchServerOptions>(PRODUCT, {
	launchOptions,
	startVirtualDisplay,
	drivenChannels,
	GpuDisplay,
	proveGpu,
	checkDisplay: (display, config) =>
		warnIfVirtualDisplayDeprecated(display, config.executablePath),
	// A Pro build's lease, or a managed proxy session, lives as long as the server.
	claim,
});

/** Launch a Playwright server. Takes the same options as `Camoucat()`. */
export async function launchServer(
	options: LaunchServerOptions = {},
): Promise<BrowserServer> {
	// A Camoucat Pro profile launches as a persistent context, which no server can serve.
	if (options.profile != null) {
		throw new ValueError(
			"launch_server() does not support 'profile': a Camoucat Pro profile launches as a " +
				"persistent context, which Playwright cannot serve over a websocket endpoint.",
		);
	}
	return SERVER.launchServer(options);
}
