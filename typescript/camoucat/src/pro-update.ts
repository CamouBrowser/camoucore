/**
 * Pro: installing a release.
 *
 * `camoucat fetch pro` asks the Pro API for a published release for
 * this machine, checks its signature against the public keys this package
 * ships (pro-release-public-keys.json) before it downloads anything, and
 * installs it beside the public builds. Mirrors `fetch` in
 * python/camoucat/src/pro_update.py. See docs/README.md.
 */
import { createPublicKey, verify as verifySignature } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import type { Writable } from "node:stream";
import { LIBRARY_VERSION } from "./__version__.js";
import { UnsupportedArchitecture, UpdateRefused } from "./exceptions.js";
import {
	type InstalledVersion,
	listInstalled,
	setActive,
} from "./multiversion.js";
import { ARCH_MAP, LOCAL_DATA, rprint } from "./paths.js";
import {
	AvailableVersion,
	CamoucatFetcher,
	RepoConfig,
	Version,
	webdl,
} from "./pkgman.js";
import {
	apiBase,
	call,
	DEFAULT_API,
	FORMER_APIS,
	HOST_OS,
	type ProBuild,
	readEnv,
	resolveKey,
} from "./pro.js";
import { PRODUCT } from "./product.js";

/** What the API signs of a release, and the domain it signs under. */
const DOMAIN = "cfp-artifact-v1\n";
const SIGNED_FIELDS = [
	"version",
	"target",
	"filename",
	"sha256",
	"size",
	"build_hash",
] as const;
/** A release's version as an install is named: `<Firefox version>-<build>`. */
const VERSION = /^(\d+(?:\.\d+)*)-([0-9A-Za-z]+(?:[.+][0-9A-Za-z]+)*)$/;
const SHA256 = /^[0-9a-f]{64}$/;
/** The folder of `browsers/` that Pro releases are installed in, and the name `camoucat list` shows. */
const REPO = "pro";
export const ED25519_SPKI = Buffer.from("302a300506032b6570032100", "hex");
/** The same file as the shipped one for another API (CAMOUCAT_PRO_API), whose releases other keys sign:
 * CAMOUCAT_PRO_KEYS, read under the launcher's name, then its old names. */
export const KEYS_ENV = PRODUCT.envVar("PRO_KEYS");

/**
 * Test seam, like browserPinDeps. `releaseKeys` is the public keys a release of
 * the default API is verified with: the body of that API's signing-keys
 * listing, public halves only. Both launchers ship this one file.
 */
export const proUpdateDeps = {
	releaseKeys: path.join(LOCAL_DATA, "pro-release-public-keys.json"),
	libraryVersion: LIBRARY_VERSION,
};

/** The release target this machine runs: `linux-x86_64`, `macos-arm64`, ... */
export function hostTarget(): string {
	const arch = ARCH_MAP[process.arch.toLowerCase()];
	if (!arch) {
		throw new UnsupportedArchitecture(
			`Architecture ${process.arch} is not supported`,
		);
	}
	return `${HOST_OS}-${arch}`;
}

/** The Ed25519 public keys that sign the releases of the API at `base`, as SPKI, by key id. */
export function releaseKeys(base: string): Map<number, Buffer> {
	let file = proUpdateDeps.releaseKeys;
	let missing = `This ${PRODUCT.name} ships no ${PRODUCT.title} Pro release key yet. Update ${PRODUCT.name}.`;
	if (base !== DEFAULT_API && !FORMER_APIS.includes(base)) {
		file = (readEnv(KEYS_ENV) ?? "").trim();
		missing = `${file} names no key.`;
		if (!fs.existsSync(file) || !fs.statSync(file).isFile()) {
			throw new UpdateRefused(
				`${base} is not the ${PRODUCT.title} Pro API this ${PRODUCT.name} ships the release keys of. ` +
					`Set ${KEYS_ENV} to the file of that API's public signing keys.`,
			);
		}
	}
	const keys = new Map<number, Buffer>();
	for (const entry of JSON.parse(fs.readFileSync(file, "utf8")).keys) {
		const raw = Buffer.from(String(entry.public_key_b64url), "base64url");
		const key = raw.subarray(0, ED25519_SPKI.length).equals(ED25519_SPKI)
			? raw.subarray(ED25519_SPKI.length)
			: raw;
		if ((entry.algorithm ?? "ed25519") !== "ed25519" || key.length !== 32) {
			throw new UpdateRefused(
				`${file} holds a key that is not an Ed25519 public key.`,
			);
		}
		keys.set(Number(entry.kid), Buffer.concat([ED25519_SPKI, key]));
	}
	if (!keys.size) {
		throw new UpdateRefused(
			`No ${PRODUCT.title} Pro release can be checked: ${missing}`,
		);
	}
	return keys;
}

/** Whether this launcher is at least the `min_driver_version` the release names. */
function launcherDrives(artifact: Record<string, any>): boolean {
	const numbers = (version: string) =>
		(/^\d+(?:\.\d+)*/.exec(version) as RegExpExecArray)[0]
			.split(".")
			.map(Number);
	if (!artifact.min_driver_version) return true;
	const mine = numbers(proUpdateDeps.libraryVersion);
	const needed = numbers(String(artifact.min_driver_version));
	for (let at = 0; at < Math.max(mine.length, needed.length); at++) {
		if (mine[at] !== needed[at]) return (mine[at] ?? -1) > (needed[at] ?? -1);
	}
	return true;
}

function verify(
	artifact: Record<string, any>,
	keys: Map<number, Buffer>,
): void {
	const kid = artifact.signature?.kid;
	const key = keys.get(kid);
	if (!key) {
		throw new UpdateRefused(
			`The release is signed by key ${JSON.stringify(kid)}, which is not a key trusted here.`,
		);
	}
	const message = Buffer.from(
		DOMAIN + SIGNED_FIELDS.map((name) => String(artifact[name])).join("\n"),
	);
	let signed = false;
	try {
		signed = verifySignature(
			null,
			message,
			createPublicKey({ key, format: "der", type: "spki" }),
			Buffer.from(String(artifact.signature.ed25519 ?? ""), "base64url"),
		);
	} catch {}
	if (!signed)
		throw new UpdateRefused("The release's signature does not verify.");
}

/** Installs the release the API resolved, as `camoucat fetch` installs a public build. */
class ProFetcher extends CamoucatFetcher {
	/** The URL is signed: it downloads the release for whoever holds it, so it is not printed. */
	static override async downloadFile(
		file: Writable,
		url: string,
	): Promise<void> {
		rprint(`Downloading the ${PRODUCT.title} Pro release`);
		await webdl(url, undefined, true, file);
	}

	constructor(artifact: Record<string, any>, version: string, build: string) {
		super(
			new RepoConfig({ repos: [REPO], name: REPO, pattern: "" }),
			new AvailableVersion({
				version: new Version(build, version),
				url: artifact.url,
				isPrerelease: false,
				assetSize: Number(artifact.size),
				sha256: artifact.sha256,
			}),
		);
	}
}

/**
 * Install the newest published release for this machine, or `version`, and
 * make it the active build.
 *
 * `build` is the Pro build already active on this machine, if one is: its API
 * is the one asked. The answer is checked against that API's public keys
 * before anything is downloaded.
 */
export async function fetchRelease(
	version: string | null,
	build: ProBuild | null,
): Promise<InstalledVersion> {
	const key = resolveKey();
	const base = apiBase(build);
	// Needed to check the release, so their absence is found before the API is asked.
	const keys = releaseKeys(base);
	const target = hostTarget();
	const artifact = await call(
		"GET",
		`/api/v1/artifacts/${encodeURIComponent(version ?? "latest")}/${target}`,
		null,
		{ key, base },
	);
	verify(artifact, keys);
	const named = VERSION.exec(String(artifact.version));
	if (
		!named ||
		artifact.target !== target ||
		(version !== null && artifact.version !== version) ||
		!SHA256.test(String(artifact.sha256)) ||
		!String(artifact.url).startsWith("https://")
	) {
		throw new UpdateRefused(
			`Asked for ${version ?? "the newest release"} for ${target}; the API answered with ` +
				`${JSON.stringify(artifact.version)} for ${JSON.stringify(artifact.target)}, which is not a release to install.`,
		);
	}
	if (!launcherDrives(artifact)) {
		throw new UpdateRefused(
			`${PRODUCT.title} Pro ${artifact.version} needs ${PRODUCT.name} ${artifact.min_driver_version} or newer, ` +
				`and this is ${proUpdateDeps.libraryVersion}. Update the launcher: npm install ${PRODUCT.name}@latest`,
		);
	}
	await new ProFetcher(artifact, named[1], named[2]).install();
	const installed = listInstalled().find(
		(iv) => iv.repoName === REPO && iv.sha256 === artifact.sha256,
	) as InstalledVersion;
	setActive(installed.relativePath);
	return installed;
}
