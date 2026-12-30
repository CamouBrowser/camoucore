/**
 * Camoucat Pro: signing in, and the session lease a Pro build starts with.
 *
 * TypeScript twin of python/camoucat/src/pro.py. The lease itself is
 * core/src/launcher/pro.ts, bound to this launcher here. This module adds what
 * only Camoucat has: the device sign-in, the gate before Pro opens, which
 * identities Pro supports on this machine, and what a host profile's browser
 * reports of it. See docs/README.md.
 */
import * as os from "node:os";
import {
	Lease as CoreLease,
	Pro,
	type ProBuild,
	readBuild,
	SECTIONS,
	sleepS,
	TARGET_OS,
} from "../../core/src/launcher/pro.js";
import { LIBRARY_VERSION } from "./__version__.js";
import {
	NotSignedIn,
	ProError,
	ProNotLaunched,
	ProUnavailable,
} from "./exceptions.js";
import { GpuDisplay } from "./gpudisplay.js";
import type { MachineClass } from "./host_machine.js";
import type { Managed } from "./managed.js";
import { OS_NAME } from "./paths.js";
import { PRODUCT } from "./product.js";
import type { ProxySession } from "./proxy_session.js";
import { ValueError } from "./pycompat.js";
import { LeakWarning, warningText } from "./warnings.js";

export {
	attachLease,
	DEFAULT_API,
	HOST_OS,
	hostFingerprintOf,
	KEY_PREFIX,
	LEASE_FILE_ENV,
	launchFailed,
	leaseFileBytes,
	masked,
	type ProBuild,
	type ProSession,
	proTiming,
	readBuild,
	refusal,
	SECTIONS,
	type SessionEnd,
	sleepS,
	TARGET_OS,
	tokenFields,
	transient,
	writePrivate,
} from "../../core/src/launcher/pro.js";

/** The variables below are named under the launcher's name (CAMOUCAT_PRO_API)
 * and read through readEnv, which falls back to its old names (CAMOUFOX_PRO_API). */
/** The variable `name` (CAMOUCAT_<key>), or an old name's when that is unset (Product.getenv). */
export function readEnv(name: string): string | undefined {
	return PRODUCT.getenv(name.slice(PRODUCT.name.length + 1));
}
export const API_ENV = PRODUCT.envVar("PRO_API");
export const KEY_ENV = PRODUCT.envVar("PRO_KEY");
export const PROFILE_WAIT_ENV = PRODUCT.envVar("PRO_PROFILE_WAIT");
/** Where a Pro build reads its remote-rendering lease from, when the lease grants one. */
export const RENDER_FILE_ENV = "RENDERFARM_FIREFOX_CONFIG";
/**
 * The API under its name before 2026-12-20, which it still answers to: a
 * Pro build from before then names it in its pro-build.json.
 */
export const FORMER_APIS: readonly string[] = ["https://api.camoufox.com"];
/**
 * The pref a Pro build reads to draw the identity on this machine's GPU (the
 * launch's `farm_gpu: false`), rather than refuse a GPU this host cannot draw.
 */
export const RENDER_LOCAL_PREF = "camoufox.pro.render_local";

// ── the lease ───────────────────────────────────────────────────────────────

/**
 * What a mint asks for beyond the build and OS, each field left out unless
 * set: `profile` names the profile to launch (and `warm_plan` the plan a new
 * one is created with), `managed: false` asks for no managed proxy (the
 * caller's own proxy is never replaced), `true` or an object asks for one
 * (`managedRequest` builds it), and `gpu: false` renders on this machine.
 */
export interface LeaseRequest {
	profile?: string;
	warm_plan?: "none" | "standard" | "continuous";
	managed?: boolean | Managed;
	gpu?: false;
	/** The WebGL vendor and renderer the identity claims, for the farm to draw on. */
	persona?: [string, string];
	/** Pro's own pool warmer: the pool profile ('prf_<uuid>') this launch presents. */
	pool_profile?: string;
	/** A new profile's hardware half: drawn, or this machine's own (SPEC-PROFILES § 13). */
	hardware?: "drawn" | "host";
}

/** A lease that also reports, for a host profile, what its browser presents of this machine. */
export class Lease extends CoreLease {
	declare readonly request: LeaseRequest;
	declare readonly machine: MachineClass | null;
	/** Whether this lease has reported what its browser observed (a host profile's, once). */
	observedReported = false;
	#reporting: Promise<unknown> | null = null;

	protected override heed(notices: unknown): void {
		logNotices(notices);
		warnHostNotices(notices);
	}

	/** Whether the lease holds a host profile: one whose hardware is this machine's (SPEC-PROFILES § 13). */
	get hostProfile(): boolean {
		return this.grants.profile?.hardware === "host";
	}

	/** Whether what the browser presents is reported, or being reported: once per lease. */
	get observing(): boolean {
		return this.observedReported || this.#reporting !== null;
	}

	/**
	 * Report once what the host profile's browser presents (PUT
	 * /leases/{id}/observed). Logged, never thrown: the profile works the same
	 * without it. Resolves to the answer, or null.
	 */
	async reportObserved(
		read: Record<string, any>,
	): Promise<Record<string, any> | null> {
		if (this.observedReported || !this.leaseId || this.released) return null;
		this.observedReported = true;
		try {
			const answer = await this.api(
				"PUT",
				`/api/v1/leases/${this.leaseId}/observed`,
				observedBody(read),
				OBSERVED_TIMEOUT_S,
			);
			this.heed(answer.notices);
			return answer;
		} catch (error) {
			const code = (error as ProError).code;
			if (code !== "observed_already_reported" && code !== "not_a_host_profile")
				console.warn(
					`${PRODUCT.name}-pro: could not report what this host profile's browser presents: ${(error as Error).message}`,
				);
			return null;
		}
	}

	/** reportObserved() without waiting; close() waits for it before ending the lease. */
	reportInBackground(read: Record<string, any>): void {
		this.#reporting = this.reportObserved(read).catch(() => null);
	}

	protected override async end(): Promise<void> {
		// A report still in flight goes first: the lease it names ends below.
		await this.#reporting;
		await super.end();
	}
}

export const PRO = new Pro(PRODUCT, {
	libraryVersion: LIBRARY_VERSION,
	signIn: `run \`${PRODUCT.name} login\`, or set ${KEY_ENV}`,
	Lease,
});

export const {
	LIVE,
	acquire,
	apiBase,
	call,
	cleanStaleLeases,
	clientName,
	credentialPath,
	forgetKey,
	hostFingerprint,
	leaseDir,
	post,
	profileWaitS,
	releaseAll,
	resolveKey,
	servedGpus,
	storedKey,
	storeKey,
} = PRO;

/** Say what the API had to say about a mint or a proxy session: a replaced static IP, and the like. */
export function logNotices(notices: unknown): void {
	if (!Array.isArray(notices)) return;
	// A host profile's machine notices are LeakWarnings (warnHostNotices), not log lines.
	PRO.logNotices(
		notices.filter((notice) => !HOST_NOTICE_LEAKS.includes(notice?.code)),
	);
}

/**
 * The lease or managed proxy session opened for these options, taken by the browser
 * about to launch with them on `display`. null for a stock build with no session.
 */
export async function claim(
	options: Record<string, any>,
	display?: unknown,
): Promise<Lease | ProxySession | null> {
	const lease = PRO.claim(options);
	if (!lease) {
		const { claim: claimProxy } = await import("./proxy_session.js");
		return claimProxy(options);
	}
	// The farm draws a farm lease's frames, so a local GPU display would only contradict them.
	if (lease.grants.gpu && display instanceof GpuDisplay) {
		await lease.release("error");
		throw new ValueError(
			`headless: "virtual-gpu" renders on this machine's GPU, and this ${PRODUCT.title} Pro lease renders on a ` +
				'remote GPU. Pass farm_gpu: false to render locally, or headless: "virtual" to let the remote GPU draw.',
		);
	}
	return lease;
}

// ── the gate ────────────────────────────────────────────────────────────────

export { WAITLIST } from "./exceptions.js";

/** The ProNotLaunched for `what`, asked for without a Pro key. */
export function missingKey(what: string): ProNotLaunched {
	return new ProNotLaunched(
		`${what} needs a ${PRODUCT.title} Pro key, and none was given (pro_key or ` +
			`${KEY_ENV}) or stored by \`${PRODUCT.name} login\`.`,
	);
}

/**
 * Whether a Pro key is at hand: `explicit` (the pro_key option), the
 * environment's, or the one `login` stored. Only reads that file: whether the
 * key is a good one is the API's to say, when the launch uses it.
 */
export function hasKey(explicit?: string | null): boolean {
	return Boolean(explicit || PRO.env("PRO_KEY") || storedKey());
}

/** Throw ProNotLaunched for `what` unless a Pro key is at hand (hasKey). */
export function requireKey(what: string, explicit?: string | null): void {
	if (!hasKey(explicit)) throw missingKey(what);
}

/** The Pro launch options, each with what it is called in a refusal, in the
 * order they are checked. A value that asks for nothing (undefined, null,
 * `managed: false`, and `farm_gpu: false`, this machine's own GPU) is not
 * asking for Pro. */
const PRO_OPTIONS: readonly string[] = [
	"profile",
	"warm_plan",
	"managed",
	"farm_gpu",
	"pool_profile",
	"hardware",
];

/** Throw ProNotLaunched for the first Pro option `options` asks for without a Pro key. */
export function checkProOptions(
	options: Readonly<Record<string, unknown>>,
	explicit?: string | null,
): void {
	const asked = PRO_OPTIONS.find((name) => {
		const value = options[name];
		return (
			value != null &&
			!((name === "managed" || name === "farm_gpu") && value === false)
		);
	});
	if (asked) requireKey(asked, explicit);
}

// ── which identities Pro supports on this machine ───────────────────────────

const OS_TITLE: Record<string, string> = {
	win: "Windows",
	mac: "macOS",
	lin: "Linux",
};

/** The identity OSes (`os` option names) Pro supports on this machine
 * (identitySupported), its own first. A Pro launch that leaves `os` out draws
 * from these. */
export function identityOses(
	hostOs: "win" | "mac" | "lin" = OS_NAME,
): string[] {
	return [...new Set([hostOs, "win"])]
		.filter((code) => identitySupported(code, hostOs))
		.map((code) => TARGET_OS[code]);
}

/**
 * Whether Pro supports an identity of `targetOs` on this machine: its own OS,
 * which it renders as that OS does, or Windows, which Pro draws on a Linux or
 * Windows machine. A Mac supports macOS only: it renders on its own GPU, and
 * the render farm is not reached from a Mac. Any other identity still
 * launches, as it does on a standard build (warnIdentityOs), rendered here.
 */
export function identitySupported(
	targetOs: string,
	hostOs: "win" | "mac" | "lin" = OS_NAME,
): boolean {
	return targetOs === hostOs || (targetOs === "win" && hostOs !== "mac");
}

/**
 * Whether a Pro launch that leaves farm_gpu unset renders on the render farm:
 * only a Windows identity (the one the farm draws) launched from Linux. On a
 * Mac or a Windows machine, and for any other identity, it renders here.
 */
export function farmByDefault(
	targetOs: string,
	hostOs: "win" | "mac" | "lin" = OS_NAME,
): boolean {
	return hostOs === "lin" && targetOs === "win";
}

/** Throw ValueError for `farm_gpu: true` on a Mac: Pro on a Mac renders on its own GPU. */
export function checkFarmGpu(
	farmGpu: boolean | null | undefined,
	hostOs: "win" | "mac" | "lin" = OS_NAME,
): void {
	if (farmGpu === true && hostOs === "mac") {
		throw new ValueError(
			`farm_gpu: true asks for the render farm, which is not available from a Mac: ${PRODUCT.title} Pro ` +
				"on a Mac renders on the Mac's own GPU. Leave farm_gpu out, or pass farm_gpu: false.",
		);
	}
}

/**
 * Warn (LeakWarning) when Pro does not support an identity of `targetOs` on
 * this machine, and return whether it does. An unsupported identity is
 * launched all the same, with this machine's rendering, as a standard build
 * launches it.
 */
export function warnIdentityOs(
	targetOs: string,
	hostOs: "win" | "mac" | "lin" = OS_NAME,
	iKnowWhatImDoing?: boolean,
): boolean {
	if (identitySupported(targetOs, hostOs)) return true;
	LeakWarning.warn(
		warningText("pro_cross_os", {
			identity: OS_TITLE[targetOs] ?? targetOs,
			host: OS_TITLE[hostOs] ?? hostOs,
		}),
		iKnowWhatImDoing,
	);
	return false;
}

/**
 * What a host profile's notices mean for the page: its hardware is not the
 * machine's it was made on, or nobody can tell. Each is a LeakWarning; the rest
 * of a lease's notices are only logged.
 */
export const HOST_NOTICE_LEAKS: readonly string[] = [
	"machine_mismatch",
	"machine_unknown",
	"observed_mismatch",
];

/** A LeakWarning for each notice that says a host profile does not present the machine it was made on. */
export function warnHostNotices(notices: unknown): void {
	if (!Array.isArray(notices)) return;
	for (const notice of notices) {
		if (
			notice &&
			typeof notice === "object" &&
			HOST_NOTICE_LEAKS.includes(notice.code) &&
			notice.message
		) {
			LeakWarning.warn(
				`${PRODUCT.title} Pro: ${notice.message} (${notice.code})`,
			);
		}
	}
}

export const OBSERVED_TIMEOUT_S = 10;
/** SPEC-PROFILES § 13.5: strings are at most this long. */
const OBSERVED_STRING_MAX = 256;

/**
 * Read in one page of a host profile's browser right after it starts: what the
 * page sees of the machine. Called in place: Playwright evaluates a string as an
 * expression, so a bare arrow function would never run.
 */
export const READ_OBSERVED = `(() => {
    let webgl = null;
    try {
        const gl = document.createElement('canvas').getContext('webgl');
        if (gl) {
            const info = gl.getExtension('WEBGL_debug_renderer_info');
            webgl = {
                vendor: String(gl.getParameter(info ? info.UNMASKED_VENDOR_WEBGL : gl.VENDOR)),
                renderer: String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)),
            };
        }
    } catch (e) {}
    return {
        webgl,
        screen: { width: screen.width, height: screen.height, device_pixel_ratio: window.devicePixelRatio },
        hardware_concurrency: navigator.hardwareConcurrency,
        device_memory: navigator.deviceMemory === undefined ? null : navigator.deviceMemory,
        platform: navigator.platform,
    };
})()`;

/** READ_OBSERVED's answer as the PUT /observed body: strings cut to the limit, numbers positive. */
export function observedBody(read: Record<string, any>): Record<string, any> {
	const text = (value: unknown) =>
		String(value ?? "").slice(0, OBSERVED_STRING_MAX);
	const positive = (value: unknown) =>
		typeof value === "number" && value > 0 ? value : 1;
	const webgl = read.webgl;
	const screen = read.screen ?? {};
	const memory = read.device_memory;
	return {
		webgl:
			webgl && typeof webgl === "object"
				? { vendor: text(webgl.vendor), renderer: text(webgl.renderer) }
				: null,
		screen: {
			width: Math.trunc(positive(screen.width)),
			height: Math.trunc(positive(screen.height)),
			device_pixel_ratio: positive(screen.device_pixel_ratio),
		},
		hardware_concurrency: Math.trunc(positive(read.hardware_concurrency)),
		device_memory: typeof memory === "number" && memory > 0 ? memory : null,
		platform: text(read.platform),
	};
}

/**
 * For a host profile's lease: read what a page of `context` (its persistent
 * context, just launched) sees of this machine, and report it in the
 * background; the lease's close() waits for the report. Logged, never thrown.
 */
export async function observe(
	lease: Lease | ProxySession | null,
	context: { newPage(): Promise<any> },
): Promise<void> {
	if (!(lease instanceof Lease) || !lease.hostProfile || lease.observing)
		return;
	let read: Record<string, any>;
	try {
		const page = await context.newPage();
		try {
			read = await page.evaluate(READ_OBSERVED);
		} finally {
			await page.close();
		}
	} catch (error) {
		console.warn(
			`${PRODUCT.name}-pro: could not read what this host profile's browser presents: ${(error as Error).message}`,
		);
		return;
	}
	lease.reportInBackground(read);
}

// ── sign-in: RFC 8628's device flow ─────────────────────────────────────────

export interface SignedIn {
	account: Record<string, any>;
	user: Record<string, any>;
	path: string;
}

/**
 * Sign in on this machine: show a code to approve in a browser, then create a
 * Pro key for this machine and store it. The key is `build`'s API's.
 */
export async function login(
	echo: (line: string) => void = console.log,
	sleep: (seconds: number) => Promise<unknown> = sleepS,
	build: ProBuild | null = null,
): Promise<SignedIn> {
	const base = apiBase(build);
	const start = await post(
		"/api/v1/device/start",
		{ client: clientName() },
		{ base },
	);
	echo(`Open ${start.verification_uri_complete}`);
	echo(`and confirm the code ${start.user_code}.`);
	let interval = Number(start.interval);
	const deadline = performance.now() + Number(start.expires_in) * 1000;
	let granted: Record<string, any>;
	for (;;) {
		await sleep(interval);
		if (performance.now() > deadline) {
			throw new NotSignedIn(
				`The sign-in code expired before it was approved. Run \`${PRODUCT.name} login\` again.`,
			);
		}
		try {
			granted = await post(
				"/api/v1/device/token",
				{ device_code: start.device_code },
				{ base },
			);
			break;
		} catch (error) {
			if (!(error instanceof ProError)) throw error;
			if (
				error.code === "authorization_pending" ||
				error instanceof ProUnavailable
			)
				continue;
			if (error.code === "slow_down") {
				interval += 5;
				continue;
			}
			if (
				["expired_token", "access_denied", "invalid_grant"].includes(
					error.code ?? "",
				)
			) {
				throw new NotSignedIn(
					`Sign-in did not complete: ${error.detail} Run \`${PRODUCT.name} login\` again.`,
				);
			}
			throw error;
		}
	}
	// The device flow grants a management token, which cannot run a browser; a
	// runtime key is what a lease is minted with, so one is created for this machine.
	const created = await post(
		"/api/v1/keys",
		{ name: `${PRODUCT.name} on ${os.hostname()}`.slice(0, 64) },
		{ key: granted.access_token, base },
	);
	return {
		account: granted.account,
		user: granted.user,
		path: storeKey(created.api_key),
	};
}

// ── camoucat pro --activate ─────────────────────────────────────────────────

/** What --activate shows of a granted section: never its credentials. The
 * lease's `egress` section is what the `managed` launch option asked for, so
 * it is shown under that name. */
const LABEL: Record<string, string> = { egress: "managed" };
const SHOWN: Record<string, string[]> = {
	egress: ["class", "country"],
	gpu: ["mode", "renderer"],
	captcha: ["remaining"],
};

function granted(name: string, section: Record<string, any>): string {
	const detail = (SHOWN[name] ?? [])
		.filter((field) => section[field] != null)
		.map((field) => String(section[field]))
		.join(", ");
	const label = LABEL[name] ?? name;
	return detail ? `${label}: granted (${detail})` : `${label}: granted`;
}

/**
 * `camoucat pro --activate`: mint a lease for the Pro build whose
 * pro-build.json is `buildFile`, for an identity of `targetOs` ('win', 'mac',
 * 'lin'), report what the lease grants, and release it. Resolves to whether
 * the API granted it.
 */
export async function activate(
	buildFile: string,
	targetOs: string,
	{
		key = null,
		echo = console.log,
	}: { key?: string | null; echo?: (line: string) => void } = {},
): Promise<boolean> {
	let build: ProBuild | null;
	let lease: Lease;
	try {
		build = readBuild(buildFile);
		if (!build) {
			echo(`[FAIL] no ${PRODUCT.title} Pro build: ${buildFile} does not exist`);
			return false;
		}
		lease = await acquire(build, targetOs, key);
	} catch (error) {
		echo(`[FAIL] lease: ${(error as Error).message}`);
		return false;
	}
	let released: boolean;
	try {
		echo(
			`[ ok ] lease verified: ${lease.leaseId} for ${build.version}, ` +
				`${lease.targetOs} identity, ${lease.fidelity} fidelity`,
		);
		for (const name of SECTIONS) {
			const section = lease.grants[name];
			echo(
				section
					? `[ ok ] ${granted(name, section)}`
					: `[ -- ] ${LABEL[name] ?? name}: not granted`,
			);
		}
	} finally {
		released = await lease.release();
	}
	echo(
		released
			? "[ ok ] lease released"
			: "[ -- ] lease not released: the API frees it when it expires",
	);
	return true;
}
