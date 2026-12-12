#!/usr/bin/env node
/**
 * The `camoucat` command, the bin of the browser repository's `camoucat`
 * package: Camoufox's command under the name Camoufox is moving to. The rest
 * of camoucore/camoucat is camoucore/camoufox's own files (package.json
 * exports), so only the command, which names itself, is a file of its own.
 */
// First: fail with the Node.js floor before any module needs it.
import "../../camoufox/src/node-floor.js";
import { runBin } from "../../core/src/launcher/bin.js";

await runBin(
	"camoucat",
	new URL("../../camoufox/src/index.js", import.meta.url).href,
	() => import("../../camoufox/src/__main__.js"),
);
