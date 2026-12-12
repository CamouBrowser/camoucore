/**
 * camoucore/camoufox: Camoucat under its name before the rename, with a
 * warning that names the new package (core/src/launcher/alias.ts). Every
 * other camoucore/camoufox/*.js is camoucat's own file (package.json).
 */

import { PRODUCT } from "../../camoucat/src/product.js";
import { warnRenamed } from "../../core/src/launcher/alias.js";

await warnRenamed("camoufox", PRODUCT);

export * from "../../camoucat/src/index.js";
