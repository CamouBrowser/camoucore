/**
 * The session lease a launcher's Pro build starts with.
 *
 * TypeScript twin of python/core/src/launcher/pro.py. A Pro build ships
 * pro-build.json beside its executable. The browser verifies a signed lease
 * from the file named by CAMOU_LEASE_FILE and will not start without one. This
 * module is the client half: it mints the lease from the Pro API, writes the
 * file, renews it while the browser runs, and releases it when the browser
 * closes. A launcher binds it to its Product (`Pro`) in its `pro` module, which
 * also holds what only its own builds have.
 */
import { execFileSync } from "node:child_process";
import { createHash, randomBytes, randomUUID } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import {
	AccountSuspended,
	BuildNotAllowlisted,
	CapabilityMismatch,
	EgressUnavailable,
	GpuLimitReached,
	GpuUnavailable,
	InvalidRequest,
	LeaseLimitReached,
	LeaseRefused,
	NotSignedIn,
	PlanRequired,
	ProClockSkew,
	ProError,
	type ProErrorFields,
	ProfileMismatch,
	ProUnavailable,
	RateLimited,
	StatePoolSealed,
	TargetUnavailable,
	TopupRequired,
	WalletEmpty,
} from "../exceptions.js";
import { OS_NAME, userConfigDir } from "../host.js";
import type { Product } from "../product.js";

/** The browser reads the lease from the file this names, whatever the launcher is called. */
export const LEASE_FILE_ENV = "CAMOU_LEASE_FILE";
export const DEFAULT_API = "https://api.camoubrowser.com";
export const KEY_PREFIX = "cfp_live_";
const CREDENTIALS = "pro-credentials.json";

/**
 * SPEC-LEASE § 10: mint retries, the heartbeat backoff table, and the skew
 * thresholds (the last is the lease grace, past which a fresh token already
 * looks expired to the browser). Seconds, and mutable for tests.
 */
export const proTiming = {
	mintRetryS: [1, 2, 4],
	heartbeatBackoffS: [5, 10, 20, 40, 60],
	heartbeatTimeoutS: 10,
	releaseTimeoutS: 5,
	unreachableWarnS: 180,
	skewWarnS: 60,
	skewRefuseS: 180,
	staleLeaseS: 24 * 3600,
	/**
	 * A profile another session holds: how long a mint waits for it (its commit
	 * releases the lease), polling at most this often. <LAUNCHER>_PRO_PROFILE_WAIT
	 * overrides the wait, in seconds; 0 refuses at once.
	 */
	profileWaitS: 120,
	profilePollS: 5,
};

/** Every Pro browser prints this line, under the first one's old name. */
const REFUSAL = /camoufox-pro: lease refused \(([^)\n]*)\)/;

export const HOST_OS = (
	{ lin: "linux", mac: "macos", win: "windows" } as const
)[OS_NAME];
export const TARGET_OS: Record<string, string> = {
	win: "windows",
	mac: "macos",
	lin: "linux",
};
/** The sections a lease answer carries, each null when the lease does not grant it. */
export const SECTIONS = ["profile", "egress", "gpu", "captcha"] as const;

const BY_CODE: Record<
	string,
	new (
		message: string,
		fields: ProErrorFields,
	) => ProError
> = {
	invalid_request: InvalidRequest,
	invalid_api_key: NotSignedIn,
	wallet_empty: WalletEmpty,
	plan_required: PlanRequired,
	topup_required: TopupRequired,
	account_suspended: AccountSuspended,
	build_not_allowlisted: BuildNotAllowlisted,
	lease_limit_reached: LeaseLimitReached,
	capability_mismatch: CapabilityMismatch,
	rate_limited: RateLimited,
	profile_mismatch: ProfileMismatch,
	state_pool_sealed: StatePoolSealed,
	gpu_unavailable: GpuUnavailable,
	gpu_limit_reached: GpuLimitReached,
	egress_unavailable: EgressUnavailable,
	target_unavailable: TargetUnavailable,
};

/** Python's getpass.getuser(): the login variables first, then the account. */
function getUser(): string {
	for (const name of ["LOGNAME", "USER", "LNAME", "USERNAME"]) {
		if (process.env[name]) return process.env[name] as string;
	}
	return os.userInfo().username;
}

// ── files only this user may read ───────────────────────────────────────────

/** Windows has no mode bits; strip inherited ACEs and grant the owner alone. */
function ownerOnly(file: string): void {
	execFileSync("icacls", [
		file,
		"/inheritance:r",
		"/grant:r",
		`${getUser()}:F`,
	]);
}

function privateDir(dir: string): void {
	fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
	if (OS_NAME === "win") ownerOnly(dir);
	else fs.chmodSync(dir, 0o700);
}

/**
 * Replace `file` atomically with a file only this user can read: a temporary
 * file beside it, fsynced, then renamed over it, so a reader never sees half a
 * file (SPEC-LEASE § 8.3).
 */
export function writePrivate(
	file: string,
	data: string,
	{ replace = true }: { replace?: boolean } = {},
): boolean {
	privateDir(path.dirname(file));
	const tmp = path.join(
		path.dirname(file),
		`${path.basename(file)}.tmp-${randomBytes(6).toString("hex")}`,
	);
	try {
		const fd = fs.openSync(tmp, "wx", 0o600);
		try {
			fs.writeSync(fd, data);
			fs.fsyncSync(fd);
		} finally {
			fs.closeSync(fd);
		}
		if (OS_NAME === "win") ownerOnly(tmp);
		if (replace) {
			fs.renameSync(tmp, file);
			return true;
		}
		// A link fails rather than replace a file another process wrote first.
		try {
			fs.linkSync(tmp, file);
			return true;
		} catch (error: any) {
			if (error?.code === "EEXIST") return false;
			throw error;
		} finally {
			fs.rmSync(tmp, { force: true });
		}
	} catch (error) {
		fs.rmSync(tmp, { force: true });
		throw error;
	}
}

export function masked(key: string): string {
	return `${KEY_PREFIX}...${key.slice(-4)}`;
}

export function transient(error: unknown): boolean {
	return error instanceof ProUnavailable || error instanceof RateLimited;
}

export const sleepS = (seconds: number) =>
	new Promise((resolve) => setTimeout(resolve, seconds * 1000));

// ── the build, and the file it reads ────────────────────────────────────────

/** What a Pro build's pro-build.json declares. */
export interface ProBuild {
	build_hash: string;
	version: string;
	target: string;
	/** The Pro API whose signing keys the build trusts; absent for the default. */
	api?: string | null;
}

/** The build's pro-build.json, or null when the build is not a Pro build. */
export function readBuild(file: string): ProBuild | null {
	if (!fs.existsSync(file)) return null;
	const declared = JSON.parse(fs.readFileSync(file, "utf-8"));
	if (!/^sha256:[0-9a-f]{64}$/.test(String(declared.build_hash))) {
		throw new Error(
			`${file} does not declare a build_hash of the form sha256:<64 hex>.`,
		);
	}
	const api = declared.api ?? null;
	if (api !== null) {
		let origin: URL | null = null;
		try {
			origin = new URL(String(api));
		} catch {}
		if (
			origin?.protocol !== "https:" ||
			origin.pathname.replace(/\/+$/, "") ||
			origin.search
		) {
			throw new Error(
				`${file} declares api ${JSON.stringify(api)}, which is not an https origin.`,
			);
		}
	}
	return {
		build_hash: declared.build_hash,
		version: String(declared.version),
		target: String(declared.target),
		api,
	};
}

/** SPEC-LEASE § 10.6. Telemetry naming this install; the API never refuses on it. */
export function hostFingerprintOf(
	hostId: string,
	osName: string,
	username: string,
): string {
	return createHash("sha256")
		.update(`cfp-host-v1\0${hostId}\0${osName}\0${username}`, "utf-8")
		.digest("hex");
}

function uuidOf(bytes: Buffer): string {
	const hex = bytes.toString("hex");
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** The binding fields, read back from the token (SPEC-LEASE § 5.2) so the file always matches it. */
export function tokenFields(token: string): Record<string, any> {
	const raw = Buffer.from(token.slice("cfl1_".length), "base64url");
	const profile = raw.subarray(26, 42);
	return {
		lease_id: uuidOf(raw.subarray(2, 18)),
		account_id: Number(raw.readBigUInt64BE(18)),
		profile_id: profile.equals(Buffer.alloc(16)) ? null : uuidOf(profile),
		build_hash: raw.subarray(42, 74).toString("hex"),
		issued_at: Number(raw.readBigUInt64BE(74)),
		expires_at: Number(raw.readBigUInt64BE(82)),
	};
}

/** SPEC-LEASE § 8.2. Byte for byte what the Python launcher writes for the same inputs. */
export function leaseFileBytes(
	token: string,
	targetOs: string,
	fidelity: string,
	writtenAt: number,
): string {
	return JSON.stringify({
		v: 1,
		...tokenFields(token),
		token,
		os: targetOs,
		fidelity,
		paths: {
			identity_bundle: null,
			font_metrics: null,
			scene_cache_dir: null,
			gpu_bundle: null,
		},
		written_at: writtenAt,
	});
}

/** The reason in a Pro browser's `lease refused` line, when a launch failed with one. */
export function refusal(error: unknown): string | null {
	return REFUSAL.exec(String((error as Error)?.message ?? error))?.[1] ?? null;
}

/** What a Pro browser or persistent context exposes of its lease, as `.pro`. */
export interface ProSession {
	/** The lease's id. */
	leaseId: string;
	/**
	 * The captcha solver the lease grants: `endpoint` is the base URL of a
	 * CaptchaKraken solve API, for the CaptchaKraken client with your Pro
	 * key. null when the lease does not grant it.
	 */
	captcha: { endpoint: string; remaining: number; expires_at?: string } | null;
}

// ── the lease ───────────────────────────────────────────────────────────────

/** Ends a lease's browser session: set for a profile whose state syncs when it closes. */
export type SessionEnd = (lease: any) => Promise<void>;

/**
 * One browser's lease: minted by `open()`, renewed on an unref'd timer, and
 * released by `release()`, which is idempotent.
 */
export class Lease {
	path = "";
	leaseId = "";
	/** The lease's sections (`SECTIONS`), each null when it does not grant it. */
	grants: Record<string, any> = {};
	/** The account the lease belongs to. */
	accountId = 0;
	/** The remote-rendering file, while the lease grants remote rendering. */
	renderPath: string | null = null;
	/** Run in place of a plain release when the browser closes. */
	onClose: SessionEnd | null = null;
	/** Run when the process exits with the browser never closed, before the release. */
	onAbort: ((lease: Lease) => void) | null = null;
	/** Sent with each heartbeat once set: whether the profile has state not yet committed. */
	stateDirty: boolean | null = null;
	/** Directories and files that go with the lease: deleted when it ends. */
	scratch: string[] = [];
	claimed = false;
	readonly #key: string;
	readonly #base: string;
	readonly #host: string;
	#seq = 0;
	#heartbeatS = 60;
	#fidelity = "native";
	#timer: NodeJS.Timeout | null = null;
	#released: Promise<boolean> | null = null;
	#closed: Promise<void> | null = null;
	#renewing = true;
	#failingSince: number | null = null;
	#failures = 0;

	constructor(
		protected readonly pro: Pro<any>,
		readonly build: ProBuild,
		readonly targetOs: string,
		key: string,
		/**
		 * What the mint asks for beyond the build and OS, each field left out
		 * unless set: `persona` names the GPU the identity claims.
		 */
		readonly request: Record<string, any> = {},
		/** This machine's class, sent with every mint. */
		readonly machine: Record<string, any> | null = null,
	) {
		this.#key = key;
		this.#base = pro.apiBase(build);
		this.#host = pro.hostFingerprint();
	}

	/** Mint the lease, and renew it from then on. */
	async open(): Promise<this> {
		await this.#mint();
		this.pro.LIVE.set(this.path, this);
		this.pro.watchExit();
		this.#schedule(this.#nextBeat());
		return this;
	}

	/** Call the API with this lease's key. */
	api(
		method: "GET" | "POST" | "PUT",
		route: string,
		payload: Record<string, any> | null = null,
		timeoutS?: number,
	): Promise<Record<string, any>> {
		return this.pro.call(method, route, payload, {
			key: this.#key,
			base: this.#base,
			timeoutS,
		});
	}

	/**
	 * An API call whose body or answer is not JSON (a profile's served state),
	 * with this lease's key. Refusals throw as `call` throws them.
	 */
	async send(
		method: "GET" | "PUT",
		route: string,
		params: Record<string, string>,
		{
			body,
			contentType,
			timeoutS = 600,
		}: {
			body?: Uint8Array<ArrayBuffer>;
			contentType?: string;
			timeoutS?: number;
		} = {},
	): Promise<Response> {
		const headers: Record<string, string> = {
			"User-Agent": this.pro.clientName(),
			Authorization: `Bearer ${this.#key}`,
		};
		if (contentType) headers["Content-Type"] = contentType;
		let response: Response;
		try {
			response = await fetch(
				`${this.#base}${route}?${new URLSearchParams(params)}`,
				{ method, headers, body, signal: AbortSignal.timeout(timeoutS * 1000) },
			);
		} catch (error) {
			throw this.pro.unreachable(this.#base, error);
		}
		if (response.status >= 400) {
			let answer: any = {};
			try {
				answer = JSON.parse(await response.text());
			} catch {}
			throw this.pro.error(
				response.status,
				answer && typeof answer === "object" && !Array.isArray(answer)
					? answer
					: {},
				response.headers.get("Retry-After"),
			);
		}
		return response;
	}

	/** What the API had to say about a mint. */
	protected heed(notices: unknown): void {
		this.pro.logNotices(notices);
	}

	async #mint(): Promise<void> {
		const body = {
			...this.request,
			build_hash: this.build.build_hash,
			os: this.targetOs,
			client: this.pro.clientName(),
			host: {
				fingerprint: this.#host,
				label: os.hostname().slice(0, 64),
				capability: {
					host: {
						os: HOST_OS,
						...(this.machine ? { machine: this.machine } : {}),
					},
				},
			},
			// One key across the retries of this mint, so a retry after a lost
			// response gets the same lease back rather than a second one.
			idempotency_key: randomUUID().replaceAll("-", ""),
		};
		let lease: Record<string, any> | undefined;
		const retries = [...proTiming.mintRetryS];
		const patience = this.pro.profileWaitS();
		let waited = 0;
		for (;;) {
			try {
				lease = await this.pro.post("/api/v1/leases", body, {
					key: this.#key,
					base: this.#base,
				});
				break;
			} catch (error) {
				if (error instanceof ProError && error.code === "lease_conflict") {
					// Another session holds the profile, most often the last one
					// still committing its state: its commit releases the lease.
					const pause = Math.min(
						error.retry_after || proTiming.profilePollS,
						proTiming.profilePollS,
					);
					if (waited + pause > patience) throw error;
					await sleepS(pause);
					waited += pause;
					continue;
				}
				const delay = retries.shift();
				if (delay === undefined || !transient(error)) throw error;
				await sleepS((error as ProError).retry_after || delay);
			}
		}
		const minted = lease as Record<string, any>;
		if (this.leaseId && this.grants.egress) {
			console.warn(
				`${this.pro.tag}: the new lease carries a new managed proxy credential; ` +
					"the running browser keeps the old one, so restart it to use the managed proxy again",
			);
		}
		this.leaseId = minted.lease_id;
		this.grants = Object.fromEntries(
			SECTIONS.map((name) => [name, minted[name] ?? null]),
		);
		this.heed(minted.notices);
		this.accountId = Number(
			minted.account_id ?? tokenFields(minted.token).account_id,
		);
		this.#seq = 0;
		this.#heartbeatS = Number(minted.limits.heartbeat_s);
		this.#fidelity = minted.host.fidelity;
		this.path ||= path.join(
			this.pro.leaseDir(),
			`${tokenFields(minted.token).lease_id}.json`,
		);
		const skew = this.pro.checkSkew(minted.server_time);
		if (Math.abs(skew) > proTiming.skewRefuseS) {
			await this.#postRelease("error");
			throw new ProClockSkew(skew);
		}
		this.#write(minted.token);
		this.#writeRender(this.grants.gpu);
	}

	/** Write the remote-rendering file verbatim, as the browser reads it, when `gpu` carries one. */
	#writeRender(gpu: Record<string, any> | null | undefined): void {
		if (this.#released || !gpu?.render) return;
		this.renderPath ??= this.path.replace(/\.json$/, ".render.json");
		writePrivate(this.renderPath, JSON.stringify(gpu.render));
	}

	/** Delete every file and directory that goes with this lease. */
	#clean(): void {
		for (const file of [this.path, this.renderPath, ...this.scratch]) {
			if (file) fs.rmSync(file, { recursive: true, force: true });
		}
	}

	/** At process exit, when nothing else can run. */
	cleanAtExit(): void {
		this.#clean();
	}

	get fidelity(): string {
		return this.#fidelity;
	}

	#write(token: string): void {
		if (this.#released) return;
		writePrivate(
			this.path,
			leaseFileBytes(
				token,
				this.targetOs,
				this.#fidelity,
				Math.floor(Date.now() / 1000),
			),
		);
	}

	#nextBeat(): number {
		// Jittered by a twelfth, so a fleet started together does not beat together.
		return this.#heartbeatS * (11 / 12 + Math.random() / 6);
	}

	#schedule(seconds: number): void {
		if (this.#released || !this.#renewing) return;
		this.#timer = setTimeout(() => void this.#beat(), seconds * 1000);
		this.#timer.unref();
	}

	/** SPEC-LEASE § 10.2 and § 10.3. */
	async #beat(): Promise<void> {
		let answer: Record<string, any>;
		try {
			answer = await this.pro.post(
				`/api/v1/leases/${this.leaseId}/heartbeat`,
				{
					seq: this.#seq + 1,
					host: { fingerprint: this.#host },
					...(this.stateDirty === null ? {} : { state_dirty: this.stateDirty }),
				},
				{
					key: this.#key,
					timeoutS: proTiming.heartbeatTimeoutS,
					base: this.#base,
				},
			);
		} catch (error) {
			if (this.#released || !this.#renewing) return;
			if (!(error instanceof ProError)) throw error;
			// A 402 cannot happen on a heartbeat (allowances are checked at
			// mint), so it is treated as the server failing.
			if (transient(error) || error.status === 402) {
				const now = performance.now();
				if (this.#failingSince === null) {
					this.#failingSince = now;
				} else if (
					now - this.#failingSince >=
					proTiming.unreachableWarnS * 1000
				) {
					console.warn(
						`${this.pro.tag}: the API has been unreachable for ${Math.round((now - this.#failingSince) / 1000)} s; ` +
							"the browser keeps running until its lease expires",
					);
					this.#failingSince = Number.POSITIVE_INFINITY; // warned; not again this outage
				}
				const table = proTiming.heartbeatBackoffS;
				this.#schedule(
					error.retry_after ||
						table[Math.min(this.#failures, table.length - 1)],
				);
				this.#failures += 1;
				return;
			}
			if (error.code === "lease_not_found") {
				// Swept after an outage, or released elsewhere: one new lease into the same file.
				try {
					await this.#mint();
				} catch (again) {
					console.error(
						`${this.pro.tag}: lease ${this.leaseId} is gone and a new one was refused: ${(again as Error).message}`,
					);
					return;
				}
				this.#failingSince = null;
				this.#failures = 0;
				this.#schedule(this.#nextBeat());
				return;
			}
			console.error(
				`${this.pro.tag}: heartbeat refused, the lease will not be renewed: ${error.message}`,
			);
			return;
		}
		if (this.#released) return;
		this.#seq += 1;
		this.pro.checkSkew(answer.server_time);
		this.#write(answer.token);
		this.#writeRender(answer.gpu);
		if (answer.gpu === null && this.grants.gpu) {
			for (const notice of answer.notices ?? []) {
				if (notice.code === "gpu_lost") {
					console.warn(
						`${this.pro.tag}: remote rendering for this browser was lost; ` +
							"restart it with a new lease to render remotely again",
					);
				}
			}
		}
		this.#failingSince = null;
		this.#failures = 0;
		this.#schedule(this.#nextBeat());
	}

	async #postRelease(reason: string): Promise<boolean> {
		for (const attempt of [0, 1]) {
			try {
				await this.pro.post(
					`/api/v1/leases/${this.leaseId}/release`,
					{ reason },
					{
						key: this.#key,
						timeoutS: proTiming.releaseTimeoutS,
						base: this.#base,
					},
				);
				return true;
			} catch (error) {
				if (attempt || !transient(error)) {
					console.warn(
						`${this.pro.tag}: releasing lease ${this.leaseId} failed: ${(error as Error).message}`,
					);
					return false;
				}
			}
		}
		return false;
	}

	/**
	 * Release the lease and delete its file. Only the first call does anything;
	 * every call resolves to whether that release reached the API.
	 */
	release(reason = "clean_exit"): Promise<boolean> {
		return this.#end(() => this.#postRelease(reason));
	}

	/** Stop renewing, for a lease about to end with a commit that releases it. */
	stopRenewing(): void {
		this.#renewing = false;
		if (this.#timer) clearTimeout(this.#timer);
	}

	/** Stop renewing and delete the files of a lease the API already released (a commit with release). */
	forget(): Promise<boolean> {
		return this.#end(async () => true);
	}

	#end(released: () => Promise<boolean>): Promise<boolean> {
		this.#released ??= (async () => {
			if (this.#timer) clearTimeout(this.#timer);
			this.pro.LIVE.delete(this.path);
			const done = await released();
			this.#clean();
			return done;
		})();
		return this.#released;
	}

	get released(): boolean {
		return this.#released !== null;
	}

	/**
	 * End the browser session: `onClose` when one is set (a profile's state
	 * sync, which releases the lease itself), else a release. Only the first
	 * call does anything.
	 */
	close(): Promise<void> {
		this.#closed ??= this.end();
		return this.#closed;
	}

	protected async end(): Promise<void> {
		if (this.onClose) await this.onClose(this);
		else await this.release();
	}
}

// ── a launcher's client ─────────────────────────────────────────────────────

/** What one launcher's client of the Pro API is made of. */
export interface ProBinding<L extends Lease> {
	/** camoucore's version (LIBRARY_VERSION). */
	libraryVersion: string;
	/** How a person gives it a key, for the messages that ask for one. */
	signIn: string;
	/** The Lease it mints. */
	Lease: new (
		...args: ConstructorParameters<typeof Lease>
	) => L;
}

/** One launcher's client of the Pro API. */
export class Pro<L extends Lease = Lease> {
	/** What this launcher's log lines and lease folder are called. */
	readonly tag: string;
	readonly notSignedIn: string;
	/** The leases of this process's browsers, by the file each is in. */
	readonly LIVE = new Map<string, L>();
	#skewWarned = false;
	#watchingExit = false;

	constructor(
		readonly product: Product,
		readonly binding: ProBinding<L>,
	) {
		this.tag = `${product.name}-pro`;
		this.notSignedIn = `${product.title} Pro needs a key: ${binding.signIn}.`;
	}

	/** The launcher's environment variable `key`, or an old name's (Product.getenv). */
	env = (key: string): string => (this.product.getenv(key) ?? "").trim();

	/** The API to call: <LAUNCHER>_PRO_API, else the one the build was made for, else the default. */
	apiBase = (build?: ProBuild | null): string =>
		(this.env("PRO_API") || build?.api || DEFAULT_API).replace(/\/+$/, "");

	clientName = (): string =>
		`${this.product.name}-js/${this.binding.libraryVersion}`;

	// ── the key ─────────────────────────────────────────────────────────────

	/**
	 * Where the stored key is read from: the launcher's config folder, or an
	 * old name's (Product.names) when only that one holds a sign-in, so a key
	 * stored before a rename is still found.
	 */
	credentialPath = (): string => {
		for (const name of this.product.names) {
			const file = path.join(userConfigDir(name), CREDENTIALS);
			if (fs.existsSync(file)) return file;
		}
		return path.join(this.product.configDir, CREDENTIALS);
	};

	/** The key stored on this machine, or null. */
	storedKey = (): string | null => {
		const file = this.credentialPath();
		let mode: number;
		try {
			mode = fs.statSync(file).mode;
		} catch (error: any) {
			if (error?.code === "ENOENT") return null;
			throw error;
		}
		if (OS_NAME !== "win" && mode & 0o077) {
			throw new Error(
				`${file} can be read by other users, so it is not used. Run: chmod 600 ${file}`,
			);
		}
		return JSON.parse(fs.readFileSync(file, "utf-8")).api_key;
	};

	/** The key to use: `explicit`, else <LAUNCHER>_PRO_KEY, else the stored one. */
	resolveKey = (explicit?: string | null): string => {
		const key = explicit || this.env("PRO_KEY") || this.storedKey();
		if (!key) throw new NotSignedIn(this.notSignedIn);
		if (!key.startsWith(KEY_PREFIX)) {
			throw new NotSignedIn(
				`A ${this.product.title} Pro key starts with ${KEY_PREFIX}. ${this.notSignedIn}`,
			);
		}
		return key;
	};

	storeKey = (key: string): string => {
		const file = this.credentialPath();
		writePrivate(file, JSON.stringify({ api_key: key }));
		return file;
	};

	/** Delete the stored key. Returns its masked form, or null when there was none. */
	forgetKey = (): string | null => {
		const file = this.credentialPath();
		if (!fs.existsSync(file)) return null;
		const key = JSON.parse(fs.readFileSync(file, "utf-8")).api_key;
		fs.rmSync(file);
		return masked(key);
	};

	// ── the API ─────────────────────────────────────────────────────────────

	error(
		status: number,
		body: Record<string, any>,
		retryAfter: string | null,
	): ProError {
		const code: string | undefined = body.error;
		let message = String(body.message || `HTTP ${status}`);
		if (code === "invalid_api_key") message = `${message} ${this.notSignedIn}`;
		if (code === "lease_limit_reached") {
			const holders: Record<string, any>[] = body.details?.holders ?? [];
			const held = holders
				.map(
					(holder) =>
						`${holder.host_label || (holder.host_fingerprint ?? "").slice(0, 12)} until ${holder.expires_at}`,
				)
				.join(", ");
			if (held) message = `${message} Held by: ${held}.`;
		}
		const Kind =
			(code && BY_CODE[code]) ||
			(status === 429
				? RateLimited
				: status >= 500
					? ProUnavailable
					: ProError);
		const wait = body.retry_after ?? retryAfter;
		return new Kind(message, {
			code,
			status,
			resolution_url: body.resolution_url,
			retry_after: wait != null ? Number.parseInt(String(wait), 10) : null,
			details: body.details,
		});
	}

	unreachable(base: string, error: unknown): ProUnavailable {
		return new ProUnavailable(
			`The ${this.product.title} Pro API at ${base} could not be reached: ${(error as Error).message}`,
		);
	}

	/** Call the Pro API. Every failure is a ProError; ProUnavailable is the retryable kind. */
	call = async (
		method: "GET" | "POST" | "PUT" | "DELETE",
		route: string,
		payload: Record<string, any> | null,
		{
			key,
			timeoutS = 30,
			base = this.apiBase(),
		}: { key?: string; timeoutS?: number; base?: string } = {},
	): Promise<Record<string, any>> => {
		const headers: Record<string, string> = { "User-Agent": this.clientName() };
		if (payload) headers["Content-Type"] = "application/json";
		if (key) headers.Authorization = `Bearer ${key}`;
		let response: Response;
		let text: string;
		try {
			response = await fetch(`${base}${route}`, {
				method,
				headers,
				body: payload ? JSON.stringify(payload) : undefined,
				signal: AbortSignal.timeout(timeoutS * 1000),
			});
			text = await response.text();
		} catch (error) {
			throw this.unreachable(base, error);
		}
		let body: any = {};
		try {
			body = JSON.parse(text);
		} catch {}
		if (response.status >= 400) {
			throw this.error(
				response.status,
				body && typeof body === "object" && !Array.isArray(body) ? body : {},
				response.headers.get("Retry-After"),
			);
		}
		return body;
	};

	post = (
		route: string,
		payload: Record<string, any>,
		options: { key?: string; timeoutS?: number; base?: string } = {},
	): Promise<Record<string, any>> => this.call("POST", route, payload, options);

	profileWaitS = (): number => {
		const raw = this.env("PRO_PROFILE_WAIT");
		if (!raw) return proTiming.profileWaitS;
		const value = Number(raw);
		if (!Number.isFinite(value)) {
			throw new Error(
				`${this.product.envVar("PRO_PROFILE_WAIT")} must be a number of seconds, not ${JSON.stringify(raw)}`,
			);
		}
		return Math.max(0, value);
	};

	/** Say what the API had to say: a replaced static IP, and the like. */
	logNotices(notices: unknown): void {
		if (!Array.isArray(notices)) return;
		for (const notice of notices) {
			if (notice && typeof notice === "object" && notice.message) {
				console.warn(
					`${this.product.name}: ${notice.message} (${notice.code ?? "notice"})`,
				);
			}
		}
	}

	checkSkew(serverTime: string): number {
		const skew = (Date.parse(serverTime) - Date.now()) / 1000;
		if (Math.abs(skew) > proTiming.skewWarnS && !this.#skewWarned) {
			this.#skewWarned = true;
			console.warn(
				`${this.tag}: this machine's clock is ${skew >= 0 ? "+" : ""}${Math.round(skew)} s off the API's; ` +
					"lease expiry is evaluated on this machine's clock; fix NTP",
			);
		}
		return skew;
	}

	// ── leases ──────────────────────────────────────────────────────────────

	/** SPEC-LEASE § 8.1. */
	leaseDir = (): string => {
		if (OS_NAME === "win") {
			return path.join(process.env.LOCALAPPDATA as string, this.tag, "leases");
		}
		const runtime = process.env.XDG_RUNTIME_DIR;
		return runtime
			? path.join(runtime, this.tag)
			: path.join(os.homedir(), ".cache", this.tag, "leases");
	};

	hostFingerprint = (): string => {
		const file = path.join(this.product.cacheDir, "pro", "host.id");
		let hostId: string;
		if (fs.existsSync(file)) {
			hostId = fs.readFileSync(file, "utf-8").trim();
		} else {
			hostId = randomBytes(16).toString("hex");
			writePrivate(file, hostId);
		}
		return hostFingerprintOf(hostId, HOST_OS, getUser());
	};

	/** Remove lease files a process that died without releasing left behind (SPEC-LEASE § 8.1). */
	cleanStaleLeases = (): void => {
		const dir = this.leaseDir();
		if (!fs.existsSync(dir)) return;
		const cutoff = Date.now() - proTiming.staleLeaseS * 1000;
		for (const name of fs.readdirSync(dir)) {
			const file = path.join(dir, name);
			try {
				if (fs.statSync(file).mtimeMs < cutoff) fs.rmSync(file);
			} catch (error: any) {
				if (error?.code !== "ENOENT") throw error;
			}
		}
	};

	/**
	 * The WebGL renderers the Pro render farm draws on for this build's
	 * `targetOs` ('win', 'mac', 'lin') identities: the only GPUs such an
	 * identity may claim. Empty when the farm draws none for that OS.
	 */
	servedGpus = async (
		build: ProBuild,
		targetOs: string,
		key?: string | null,
	): Promise<Set<string>> => {
		const query = new URLSearchParams({
			build_hash: build.build_hash,
			os: TARGET_OS[targetOs],
		});
		const answer = await this.call("GET", `/api/v1/gpus?${query}`, null, {
			key: this.resolveKey(key),
			base: this.apiBase(build),
		});
		return new Set(answer.renderers as string[]);
	};

	/** Mint a lease for a Pro build about to launch an identity of `targetOs` ('win', 'mac', 'lin'). */
	acquire = async (
		build: ProBuild,
		targetOs: string,
		key?: string | null,
		request: L["request"] = {},
		machine: L["machine"] = null,
	): Promise<L> => {
		const resolved = this.resolveKey(key);
		this.cleanStaleLeases();
		return new this.binding.Lease(
			this,
			build,
			TARGET_OS[targetOs],
			resolved,
			request,
			machine,
		).open();
	};

	/**
	 * The lease minted for these launch options, taken by the browser about to
	 * launch with them. null for a build that has none.
	 */
	claim(options: Record<string, any>): L | null {
		const lease = this.LIVE.get(String(options.env?.[LEASE_FILE_ENV]));
		if (!lease) return null;
		if (lease.claimed) {
			throw new Error(
				`These launch options' ${this.product.title} Pro lease is already held by another browser. ` +
					"Each browser needs its own: call launchOptions() once per browser.",
			);
		}
		lease.claimed = true;
		return lease;
	}

	/**
	 * A process that ends without closing its browsers still gives their leases
	 * back: `beforeExit` has a loop left to release on, and `exit` can only
	 * delete the files.
	 */
	watchExit(): void {
		if (this.#watchingExit) return;
		this.#watchingExit = true;
		process.on("beforeExit", () => {
			for (const lease of this.LIVE.values()) {
				this.#abort(lease);
				void lease.release("driver_shutdown");
			}
		});
		process.on("exit", () => {
			for (const lease of this.LIVE.values()) {
				this.#abort(lease);
				lease.cleanAtExit();
			}
		});
	}

	/** A lease whose browser never closed: keep what the next launch of its profile needs. */
	#abort(lease: L): void {
		const hook = lease.onAbort;
		lease.onAbort = null;
		try {
			hook?.(lease);
		} catch (error) {
			console.warn(
				`${this.tag}: keeping lease ${lease.leaseId}'s state for the next launch failed: ${(error as Error).message}`,
			);
		}
	}

	/** Release every lease this process holds, as process exit does. */
	releaseAll = async (): Promise<void> => {
		await Promise.all(
			[...this.LIVE.values()].map((lease) => {
				this.#abort(lease);
				return lease.release("driver_shutdown");
			}),
		);
	};
}

/** What ends with its browser: a lease, or what a launcher opens in place of one. */
export interface Held {
	leaseId: string;
	grants: Record<string, any>;
	release(reason?: string): Promise<unknown>;
	close(): Promise<void>;
}

/**
 * For a launch that threw `error`: release its lease, and throw LeaseRefused
 * when the browser exited because it refused the lease.
 */
export async function launchFailed(
	lease: Held | null,
	error: unknown,
): Promise<void> {
	await lease?.release("error");
	const reason = refusal(error);
	if (reason !== null) throw new LeaseRefused(reason);
}

/**
 * End `lease`'s session when the browser or persistent context emits `event`,
 * make `close()` resolve only once that is done (a profile's state is synced
 * by then), and expose the session as `target.pro`.
 */
export function attachLease<
	T extends {
		on(event: any, listener: () => void): unknown;
		close(...args: any[]): Promise<void>;
	},
>(
	lease: Held,
	target: T,
	event: "disconnected" | "close",
): T & { pro: ProSession } {
	// A failed sync has already said why; close() still rejects with it.
	target.on(event, () => void lease.close().catch(() => undefined));
	const close = target.close.bind(target);
	target.close = async (...args: any[]) => {
		await close(...args);
		await lease.close();
	};
	return Object.assign(target, {
		pro: { leaseId: lease.leaseId, captcha: lease.grants.captcha ?? null },
	});
}
