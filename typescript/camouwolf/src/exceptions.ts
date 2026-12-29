/**
 * The errors this launcher throws. Most are camoucore's
 * (core/src/exceptions.ts), re-exported so a caller catches the same class
 * whichever launcher threw it; the ones named for this launcher or its engine
 * are defined here. TypeScript twin of python/camouwolf/src/exceptions.py.
 */

import { BrowserNotInstalled, ValueError } from "../../core/src/exceptions.js";

// Every one of them is part of this module's API.
export * from "../../core/src/exceptions.js";

export class NonChromeFingerprint extends Error {
	constructor(message?: string) {
		super(message ?? "A passed fingerprint is not a Chrome fingerprint.");
		this.name = "NonChromeFingerprint";
	}
}

export class CamouwolfNotInstalled extends BrowserNotInstalled {
	constructor(message?: string) {
		super(message ?? "Camouwolf is not installed.");
		this.name = "CamouwolfNotInstalled";
	}
}

/**
 * Raised when the identity contradicts itself in a way a page can read, such
 * as a user agent and client hints naming different operating systems.
 */
export class IncoherentIdentity extends ValueError {
	name = "IncoherentIdentity";
}

/** Raised when the identity claims an OS this host cannot pass for. */
export class UnsupportedOSSpoof extends ValueError {
	name = "UnsupportedOSSpoof";
}

/** Raised when an option needs Camouwolf Pro, which is not released yet. */
export class ProNotAvailable extends ValueError {
	name = "ProNotAvailable";
}
