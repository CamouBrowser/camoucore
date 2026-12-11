/**
 * The browser build this copy of the library was released with: this
 * launcher's binding of core/src/launcher/browser-pin.ts, which says how the
 * pin is chosen. Twin of python/camouwolf/src/browser_pin.py.
 */

import * as path from "node:path";
import { BrowserPins } from "../../core/src/launcher/browser-pin.js";
import { LOCAL_DATA } from "./paths.js";
import { PRODUCT } from "./product.js";

export {
	type BrowserPin,
	BrowserPins,
	isExplicitChoice,
	pinMatches,
	pinSpec,
} from "../../core/src/launcher/browser-pin.js";

export const PINS = new BrowserPins(
	PRODUCT,
	path.join(LOCAL_DATA, "browser-pin.json"),
	import.meta.url,
);

/** Test seam: where the pin is read from. */
export const browserPinDeps = PINS.deps;

export const {
	pinFile,
	loadPin,
	effectivePin,
	warnIfUnpaired,
	resetUnpairedWarning,
} = PINS;
