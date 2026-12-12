/**
 * The errors this launcher throws. Most are camoucore's
 * (core/src/exceptions.ts), re-exported so a caller catches the same class
 * whichever launcher threw it; the ones named for this launcher or its engine
 * are defined here. TypeScript twin of python/camoucat/src/exceptions.py.
 */

import { BrowserNotInstalled } from "../../core/src/exceptions.js";

// Every one of them is part of this module's API.
export * from "../../core/src/exceptions.js";

export class NonFirefoxFingerprint extends Error {
	constructor(message?: string) {
		super(message ?? "A passed fingerprint is not a Firefox fingerprint.");
		this.name = "NonFirefoxFingerprint";
	}
}

export class CamoucatNotInstalled extends BrowserNotInstalled {
	constructor(message?: string) {
		super(message ?? "Camoucat is not installed.");
		this.name = "CamoucatNotInstalled";
	}
}

/** Its name before Camoufox became Camoucat. */
export { CamoucatNotInstalled as CamoufoxNotInstalled };
