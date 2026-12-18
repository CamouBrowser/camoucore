/**
 * The errors this launcher throws. Most are camoucore's
 * (core/src/exceptions.ts), re-exported so a caller catches the same class
 * whichever launcher threw it; the ones named for this launcher or its engine
 * are defined here. TypeScript twin of python/camoucat/src/exceptions.py.
 */

import { BrowserNotInstalled, ValueError } from "../../core/src/exceptions.js";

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

export interface ProErrorFields {
	code?: string | null;
	status?: number | null;
	resolution_url?: string | null;
	retry_after?: number | null;
	details?: Record<string, any> | null;
}

/**
 * Raised when Pro cannot start a session. `code` is the API's stable
 * error code, `message` its explanation, and `resolution_url` the page that
 * fixes it, when there is one.
 */
export class ProError extends Error {
	readonly code: string | null;
	readonly status: number | null;
	readonly resolution_url: string | null;
	readonly retry_after: number | null;
	readonly details: Record<string, any>;
	readonly detail: string;

	constructor(message: string, fields: ProErrorFields = {}) {
		super(
			fields.resolution_url ? `${message} ${fields.resolution_url}` : message,
		);
		this.name = new.target.name;
		this.detail = message;
		this.code = fields.code ?? null;
		this.status = fields.status ?? null;
		this.resolution_url = fields.resolution_url ?? null;
		this.retry_after = fields.retry_after ?? null;
		this.details = fields.details ?? {};
	}
}

/** What the API served for a Pro release is not the release it
 * signed. Nothing is installed. */
export class UpdateRefused extends ProError {
	constructor(message: string) {
		super(message, { code: "update_refused" });
	}
}
/** No Pro key, or the API does not accept it. */
export class NotSignedIn extends ProError {}
/** The API rejected the lease request itself. */
export class InvalidRequest extends ProError {}
/** The account's wallet cannot pay for what the launch asked for: a managed
 * proxy, or a static IP's first month. Top up, or turn on auto-refill. */
export class WalletEmpty extends ProError {}
/** The launch asks for a feature the account's plan does not include;
 * `details.feature` names it. */
export class PlanRequired extends ProError {}
/** An account that has never added credits is creating its first profile. */
export class TopupRequired extends ProError {}
/** The account is suspended. */
export class AccountSuspended extends ProError {}
/** The browser is not a published Pro release, or was revoked. */
export class BuildNotAllowlisted extends ProError {}
/** Every concurrent browser the plan includes is already running. */
export class LeaseLimitReached extends ProError {}
/** This machine cannot present the requested identity. */
export class CapabilityMismatch extends ProError {}
/** The API still refuses for rate after the retries. */
export class RateLimited extends ProError {}
/** The Pro API cannot be reached, or fails, after the retries. */
export class ProUnavailable extends ProError {}
/** The profile exists with another OS, warm plan or managed proxy than the launch asked for. */
export class ProfileMismatch extends ProError {}
/** The profile's state is sealed for the warm pool, so this machine cannot sync it. */
export class StatePoolSealed extends ProError {}
/** No exit of the managed proxy's provider matches the network and country; `details.available_classes` lists what it can serve. */
export class EgressUnavailable extends ProError {}
/** The provider has no exit on the region, city, ISP or ASN asked for, or no static IP in stock on it; `details.listing` is the route to choose from (`proxyTargets`). */
export class TargetUnavailable extends ProError {}
/** Every remote GPU the plan includes is in use; retry after `retry_after`, or launch with `gpu: false`. */
export class GpuLimitReached extends ProError {}
/** No remote GPU can serve this Windows identity now; retry after `retry_after`, or launch with `gpu: false`. */
export class GpuUnavailable extends ProError {}

/** This machine's clock is so far from the API's that a fresh lease would
 * look expired to the browser. */
export class ProClockSkew extends ProError {
	readonly skew: number;

	constructor(skew: number) {
		const rounded = Math.round(skew);
		super(
			`This machine's clock is ${rounded >= 0 ? "+" : ""}${rounded} s off the Pro API's. ` +
				"Lease expiry is evaluated on this machine's clock; fix NTP.",
			{ code: "clock_skew" },
		);
		this.skew = skew;
	}
}

/** A Pro browser refused the lease it was started with. */
export class LeaseRefused extends ProError {
	readonly reason: string;

	constructor(reason: string) {
		super(`The browser refused its Pro lease (${reason}).`, {
			code: "lease_refused",
		});
		this.reason = reason;
	}
}
