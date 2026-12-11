#!/usr/bin/env node
/**
 * The `camoufox` CLI: this launcher's binding of core/src/launcher/cli.ts.
 *
 * TypeScript twin of python/camoufox/src/__main__.py.
 */
// First: fail with the Node.js floor before any module needs it.
import "./node-floor.js";
import { BrowserUpdate, Cli } from "../../core/src/launcher/cli.js";
import { LIBRARY_VERSION } from "./__version__.js";
import { CamoufoxFetcher, PKGMAN } from "./pkgman.js";

/** Checks & updates Camoufox. */
export class CamoufoxUpdate extends BrowserUpdate(CamoufoxFetcher) {}

export const CLI = new Cli(PKGMAN, {
	libraryVersion: LIBRARY_VERSION,
	update: CamoufoxUpdate,
	exampleVersion: "135.0-beta.25",
	browser: async () => (await import("./sync_api.js")).Camoufox,
	launchServer: async () => (await import("./server.js")).launchServer,
	virtualGpu: async () => (await import("./gpudisplay.js")).VIRTUAL_GPU,
	// The inspector's own cursor is enough.
	testConfig: { showcursor: false },
});

void CLI.run(process.argv);
