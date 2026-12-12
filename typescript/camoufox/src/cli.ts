#!/usr/bin/env node
/**
 * The `camoufox` command, the bin of the browser repository's `camoufox`
 * package: Camoucat's command under its name before the rename, with a
 * warning that names the new package (core/src/launcher/alias.ts).
 */
// First: fail with the Node.js floor before any module needs it.
import "../../camoucat/src/node-floor.js";
import { PRODUCT } from "../../camoucat/src/product.js";
import { warnRenamed } from "../../core/src/launcher/alias.js";
import { runBin } from "../../core/src/launcher/bin.js";

await warnRenamed("camoufox", PRODUCT);

await runBin(
	"camoufox",
	new URL("../../camoucat/src/index.js", import.meta.url).href,
	() => import("../../camoucat/src/__main__.js"),
);
