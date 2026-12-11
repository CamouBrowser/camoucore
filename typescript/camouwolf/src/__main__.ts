#!/usr/bin/env node
/**
 * The `camouwolf` CLI: this launcher's binding of core/src/launcher/cli.ts.
 *
 * TypeScript twin of python/camouwolf/src/__main__.py.
 */
// First: fail with the Node.js floor before any module needs it.
import "./node-floor.js";
import { BrowserUpdate, Cli } from "../../core/src/launcher/cli.js";
import { LIBRARY_VERSION } from "./__version__.js";
import { DEFAULTS_FILE } from "./paths.js";
import { CamouwolfFetcher, PKGMAN } from "./pkgman.js";

/** Checks & updates Camouwolf. */
export class CamouwolfUpdate extends BrowserUpdate(CamouwolfFetcher) {}

export const CLI = new Cli(PKGMAN, {
	libraryVersion: LIBRARY_VERSION,
	update: CamouwolfUpdate,
	exampleVersion: "152.0.7977.42-alpha.1",
	browser: async () => (await import("./sync_api.js")).Camouwolf,
	launchServer: async () => (await import("./server.js")).launchServer,
	virtualGpu: async () => (await import("./gpudisplay.js")).VIRTUAL_GPU,
	fetchDefaultAddons: async () => {
		const { fetchDefaultAddons } = await import("./addons.js");
		await fetchDefaultAddons();
	},
	defaultsFile: DEFAULTS_FILE,
});

void CLI.run(process.argv);
