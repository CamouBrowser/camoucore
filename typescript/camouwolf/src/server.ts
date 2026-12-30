/**
 * Playwright server mode: this launcher's binding of
 * core/src/launcher/server.ts. TypeScript twin of python/camouwolf/src/server.py.
 */

import { Server } from "../../core/src/launcher/server.js";
import { GpuDisplay, proveGpu } from "./gpudisplay.js";
import { drivenChannels } from "./humanize.js";
import { PRO } from "./pro.js";
import { PRODUCT } from "./product.js";
import {
	type GpuDisplayOptions,
	type Headless,
	type LaunchOptions,
	launchOptions,
	startVirtualDisplay,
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
	 * `"virtual-gpu"` a headless Xorg server bound to one GPU. */
	headless?: Headless;
}

export const SERVER = new Server<LaunchServerOptions>(PRODUCT, {
	launchOptions,
	startVirtualDisplay,
	drivenChannels,
	GpuDisplay,
	proveGpu,
	// A Pro build's lease lives as long as the server.
	claim: async (options) => PRO.claim(options),
});

/** Launch a Playwright server. Takes the same options as `Camouwolf()`. */
export const { launchServer } = SERVER;
