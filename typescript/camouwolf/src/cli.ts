#!/usr/bin/env node
/**
 * The `camouwolf` command, the bin of the browser repository's `camouwolf` package
 * (RELEASING.md, "The wrapper packages"): core/src/launcher/bin.ts.
 */
// First: fail with the Node.js floor before any module needs it.
import "./node-floor.js";
import { runBin } from "../../core/src/launcher/bin.js";

await runBin(
	"camouwolf",
	new URL("./index.js", import.meta.url).href,
	() => import("./__main__.js"),
);
