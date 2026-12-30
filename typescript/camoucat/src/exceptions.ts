/**
 * The errors this launcher throws. Most are camoucore's
 * (core/src/exceptions.ts), re-exported so a caller catches the same class
 * whichever launcher threw it; the ones named for this launcher or its engine
 * are defined here. TypeScript twin of python/camoucat/src/exceptions.py.
 */

import {
	BrowserNotInstalled,
	ProError,
	ValueError,
} from "../../core/src/exceptions.js";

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

/** What every Pro feature says to a launch that has no Pro key. */
export const WAITLIST =
	"We will be launching soon! Please join the waitlist here: camoubrowser.com";

/**
 * A Pro feature asked for without a Pro key: Pro has not opened yet, and the
 * message says where its waitlist is. Not a ProError, since no API refused it.
 */
export class ProNotLaunched extends ValueError {
	constructor(prefix: string) {
		super(`${prefix} ${WAITLIST}`);
		this.name = "ProNotLaunched";
	}
}

/** What the API served for a Pro release is not the release it
 * signed. Nothing is installed. */
export class UpdateRefused extends ProError {
	constructor(message: string) {
		super(message, { code: "update_refused" });
	}
}
