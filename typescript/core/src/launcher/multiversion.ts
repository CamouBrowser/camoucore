/**
 * A launcher's browser builds, installed side by side.
 *
 * TypeScript twin of python/core/src/launcher/multiversion.py. Each build is
 * installed to `<cache>/browsers/<repo>/<version>-<build>-<sha8>/`;
 * `config.json` beside them records the active one and the user's channel or
 * pinned build, and `repo_cache.json` what the last `<launcher> sync` found.
 * A launcher's Pkgman (./pkgman.ts) owns its Multiversion.
 */
import { randomUUID } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { finished } from "node:stream/promises";
import { flattenSingleRoot, rprint, unzip, verifySha256 } from "../download.js";
import { INSTALL_FLAG, type Product } from "../product.js";
import { comparePyStr } from "../pycompat.js";
import { pinMatches } from "./browser-pin.js";
// pkgman.ts constructs this module's Multiversion and this module reads
// pkgman's helpers; every use below sits inside a function body, so the ESM
// cycle resolves before any binding is read.
import {
	type AvailableVersion,
	type BrowserFetcher,
	formatAssetDate,
	makeExecutable,
	type Pkgman,
	type Version,
} from "./pkgman.js";

/** How old an unfinished install is when its process must have been killed. */
const ABANDONED_MS = 24 * 3600 * 1000;

/** Python's shutil.rmtree(dir, ignore_errors=True). */
function removeQuietly(dir: string): void {
	try {
		fs.rmSync(dir, { recursive: true, force: true });
	} catch {
		// Left for a later install to remove.
	}
}

/** A launcher's config.json. */
export interface LauncherConfig {
	active_version?: string | null;
	channel?: string;
	pinned?: string;
	pinned_sha?: string;
	geoip?: string;
	[key: string]: unknown;
}

export interface CachedVersion {
	version: string;
	build: string;
	url: string;
	is_prerelease?: boolean;
	asset_id?: number;
	asset_size?: number;
	asset_updated_at?: string;
	sha256?: string;
	created_at?: string;
	interface?: number;
}

export interface RepoCache {
	repos?: Array<{ name: string; versions?: CachedVersion[] }>;
	[key: string]: unknown;
}

/**
 * Keep one cache entry per version-build, the newest by created_at.
 */
export function latestPerBuild(versions: CachedVersion[]): CachedVersion[] {
	const best = new Map<string, CachedVersion>();
	for (const v of versions) {
		const key = `${v.version}-${v.build}`;
		const cur = best.get(key);
		if (!cur || (v.created_at ?? "") > (cur.created_at ?? "")) {
			best.set(key, v);
		}
	}
	return [...best.values()].sort((a, b) => {
		const byVersion = comparePyStr(b.version, a.version);
		if (byVersion !== 0) return byVersion;
		return comparePyStr(b.created_at ?? "", a.created_at ?? "");
	});
}

/**
 * Information about an installed browser build.
 */
export class InstalledVersion {
	repoName: string;
	version: Version;
	path: string;
	isActive: boolean;
	isPrerelease: boolean;
	assetId?: number;
	assetSize?: number;
	assetUpdatedAt?: string;
	sha256?: string;
	createdAt?: string;

	constructor(init: {
		repoName: string;
		version: Version;
		path: string;
		isActive?: boolean;
		isPrerelease?: boolean;
		assetId?: number;
		assetSize?: number;
		assetUpdatedAt?: string;
		sha256?: string;
		createdAt?: string;
	}) {
		this.repoName = init.repoName;
		this.version = init.version;
		this.path = init.path;
		this.isActive = init.isActive ?? false;
		this.isPrerelease = init.isPrerelease ?? false;
		this.assetId = init.assetId;
		this.assetSize = init.assetSize;
		this.assetUpdatedAt = init.assetUpdatedAt;
		this.sha256 = init.sha256;
		this.createdAt = init.createdAt;
	}

	/** Folder name, e.g. 150.0.2-beta.25-8020db3b. */
	get folderName(): string {
		return path.basename(this.path);
	}

	/** Path relative to the install directory, e.g. browsers/official/150.0.2-beta.25. */
	get relativePath(): string {
		return `browsers/${this.repoName}/${this.folderName}`;
	}

	/** Channel display string (like official/stable/134.0.2-beta.20). */
	get channelPath(): string {
		const ctype = this.isPrerelease ? "prerelease" : "stable";
		return `${this.repoName}/${ctype}/${this.version.fullString}`;
	}

	/**
	 * Compare with an available version and return change indicators.
	 */
	getChanges(available: AvailableVersion): string[] {
		const changes: string[] = [];
		if (this.isPrerelease && !available.isPrerelease) {
			changes.push("prerelease -> stable");
		} else if (!this.isPrerelease && available.isPrerelease) {
			changes.push("stable -> prerelease");
		}

		if (this.assetUpdatedAt && available.assetUpdatedAt) {
			if (this.assetUpdatedAt !== available.assetUpdatedAt) {
				changes.push("asset updated");
			}
		} else if (this.assetSize && available.assetSize) {
			if (this.assetSize !== available.assetSize) {
				changes.push("asset updated");
			}
		}

		return changes;
	}
}

/**
 * Install folder name with an optional sha8 suffix.
 */
function versionFolderName(
	version: string,
	build: string,
	sha8: string = "",
): string {
	const base = `${version}-${build}`;
	return sha8 ? `${base}-${sha8}` : base;
}

/**
 * The install folder for a catalog item: version-build-sha8/, else a legacy
 * version-build/ when its sha matches or `count` says the item is unambiguous.
 */
export function findInstall(
	versionBuild: string,
	sha256: string | undefined,
	installed: InstalledVersion[],
	count: number = 1,
): InstalledVersion | null {
	const byFolder = new Map(installed.map((iv) => [iv.folderName, iv]));
	const sha8 = (sha256 ?? "").slice(0, 8);
	if (sha8) {
		const exact = byFolder.get(`${versionBuild}-${sha8}`);
		if (exact) return exact;
	}
	const legacy = byFolder.get(versionBuild);
	if (!legacy) return null;
	if (legacy.sha256) {
		return legacy.sha256 === sha256 ? legacy : null;
	}
	return count <= 1 ? legacy : null;
}

/**
 * Short tag to tell coexisting installs apart: date, else sha8.
 */
export function installedLabel(iv: InstalledVersion): string {
	if (iv.createdAt) {
		const date = formatAssetDate(iv.createdAt);
		if (date) return date;
	}
	return (iv.sha256 ?? "").slice(0, 8);
}

/** One launcher's installed builds, under its Pkgman's install directory. */
export class Multiversion {
	readonly product: Product;

	constructor(readonly pkgman: Pkgman) {
		this.product = pkgman.product;
	}

	// Where everything is, under the Pkgman's install directory.

	get installDir(): string {
		return this.pkgman.installDir;
	}

	get browsersDir(): string {
		return path.join(this.installDir, "browsers");
	}

	get configFile(): string {
		return path.join(this.installDir, "config.json");
	}

	get repoCacheFile(): string {
		return path.join(this.installDir, "repo_cache.json");
	}

	/** Marks an install directory written in the versioned layout. */
	get compatFlag(): string {
		return path.join(this.installDir, INSTALL_FLAG);
	}

	/**
	 * Load user config from disk, or return an empty object.
	 */
	loadConfig = (): LauncherConfig => {
		if (fs.existsSync(this.configFile)) {
			try {
				return JSON.parse(fs.readFileSync(this.configFile, "utf-8"));
			} catch {
				// Corrupt config: treat as absent, exactly as the Python twin does.
			}
		}
		return {};
	};

	/**
	 * Get the default repo's stable channel string (like official/stable).
	 */
	getDefaultChannel = (): string =>
		`${this.pkgman.hooks.RepoConfig.getDefaultName().toLowerCase()}/stable`;

	/**
	 * Save user config to disk.
	 */
	saveConfig = (config: LauncherConfig): void => {
		fs.mkdirSync(this.installDir, { recursive: true });
		fs.writeFileSync(this.configFile, JSON.stringify(config, null, 2));
	};

	/**
	 * Load cached repo data from disk.
	 */
	loadRepoCache = (): RepoCache => {
		if (fs.existsSync(this.repoCacheFile)) {
			try {
				return JSON.parse(fs.readFileSync(this.repoCacheFile, "utf-8"));
			} catch {
				// Corrupt cache: treat as absent.
			}
		}
		return {};
	};

	/**
	 * Save repo cache to disk.
	 */
	saveRepoCache = (cache: RepoCache): void => {
		fs.mkdirSync(this.installDir, { recursive: true });
		fs.writeFileSync(this.repoCacheFile, JSON.stringify(cache, null, 2));
	};

	/**
	 * Get the display name for a repo from the repo config, lowercased.
	 */
	getRepoName = (githubRepo: string): string => {
		for (const repo of this.pkgman.hooks.RepoConfig.loadRepos()) {
			if (repo.repos.includes(githubRepo)) {
				return repo.name.toLowerCase();
			}
		}
		return githubRepo.split("/")[0].toLowerCase();
	};

	/**
	 * Find an installed version by its build string.
	 */
	findInstalledByBuild = (
		build: string,
		repoName?: string,
	): InstalledVersion | null => {
		for (const v of this.listInstalled()) {
			if (v.version.build === build && (!repoName || v.repoName === repoName)) {
				return v;
			}
		}
		return null;
	};

	/**
	 * Scan browsers/ for installed versions, sorted by repo then version descending.
	 */
	listInstalled = (): InstalledVersion[] => {
		const installed: InstalledVersion[] = [];
		const config = this.loadConfig();
		const pin = this.pkgman.pins.effectivePin(config);
		const active = pin ? null : config.active_version;
		const browsersDir = this.browsersDir;

		if (!fs.existsSync(browsersDir)) return installed;

		for (const repoEntry of fs.readdirSync(browsersDir, {
			withFileTypes: true,
		})) {
			if (!repoEntry.isDirectory() || repoEntry.name.startsWith(".")) continue;
			const repoDir = path.join(browsersDir, repoEntry.name);

			for (const versionEntry of fs.readdirSync(repoDir, {
				withFileTypes: true,
			})) {
				// A dot folder is an install still being unpacked.
				if (!versionEntry.isDirectory() || versionEntry.name.startsWith("."))
					continue;
				const versionDir = path.join(repoDir, versionEntry.name);
				const versionJson = path.join(versionDir, "version.json");
				if (!fs.existsSync(versionJson)) continue;

				try {
					const ver = this.pkgman.versionFromPath(versionDir);
					const versionData = JSON.parse(fs.readFileSync(versionJson, "utf-8"));
					const relPath = `browsers/${repoEntry.name}/${versionEntry.name}`;
					installed.push(
						new InstalledVersion({
							repoName: repoEntry.name,
							version: ver,
							path: versionDir,
							isActive: relPath === active,
							isPrerelease: versionData.prerelease ?? false,
							assetId: versionData.asset_id,
							assetSize: versionData.asset_size,
							assetUpdatedAt: versionData.asset_updated_at,
							sha256: versionData.sha256,
							createdAt: versionData.created_at,
						}),
					);
				} catch {
					// Missing/corrupt version.json: not an install we can use.
				}
			}
		}

		installed.sort((a, b) => {
			const byRepo = comparePyStr(b.repoName, a.repoName);
			if (byRepo !== 0) return byRepo;
			return b.version.compare(a.version);
		});
		const paired =
			pin &&
			installed.find((v) =>
				pinMatches(pin, v.repoName, v.version.version ?? "", v.version.build),
			);
		if (paired) paired.isActive = true;
		return installed;
	};

	/**
	 * Get the path to the active version, or null if no version is active.
	 */
	getActivePath = (): string | null => {
		const config = this.loadConfig();

		// A released library launches the build it was released with, whatever
		// active_version names, unless the user explicitly chose otherwise.
		if (this.pkgman.pins.effectivePin(config)) {
			return this.listInstalled().find((v) => v.isActive)?.path ?? null;
		}

		const active = config.active_version;
		if (active) {
			const activePath = path.join(this.installDir, active);
			if (
				fs.existsSync(activePath) &&
				fs.existsSync(path.join(activePath, "version.json"))
			) {
				return activePath;
			}
		}

		// Only auto-select if the user didn't set a channel or pin
		if (!config.channel && !config.pinned) {
			const installed = this.listInstalled();
			if (installed.length) {
				config.active_version = installed[0].relativePath;
				this.saveConfig(config);
				return installed[0].path;
			}
		}

		return null;
	};

	/**
	 * Launch this install, by its relative path, when nothing pins another.
	 *
	 * Under a pin nothing reads active_version here, so it is left alone: an
	 * older launcher sharing this folder may launch the build it names.
	 */
	setActive = (relativePath: string): void => {
		const config = this.loadConfig();
		if (this.pkgman.pins.effectivePin(config)) return;
		config.active_version = relativePath;
		this.saveConfig(config);
	};

	/**
	 * Find an installed version by path, build, full version, or repo/build.
	 */
	findInstalledVersion = (specifier: string): string | null => {
		const installed = this.listInstalled();
		if (!installed.length) return null;

		const lower = specifier.toLowerCase();

		for (const v of installed) {
			if (
				v.relativePath === specifier ||
				v.relativePath === `browsers/${specifier}`
			) {
				return v.path;
			}
			if (
				`browsers/${v.repoName}/${v.version.fullString}`.endsWith(specifier) ||
				`${v.repoName}/${v.version.build}`.toLowerCase() === lower ||
				v.version.build.toLowerCase() === lower ||
				v.version.fullString.toLowerCase() === lower ||
				v.version.version?.toLowerCase() === lower
			) {
				return v.path;
			}
		}

		return null;
	};

	/**
	 * Install to browsers/{repoName}/{version}-{build}-{sha8}; the suffix is
	 * omitted when the release carries no sha.
	 *
	 * The build is unpacked into a dot folder beside that one and renamed into
	 * place, so the folder appears whole, and installs of one build at the same
	 * time do not touch each other's files: the first to finish stays.
	 */
	installVersioned = async (
		fetcher: BrowserFetcher,
		replace: boolean = false,
	): Promise<boolean> => {
		const { name, title } = this.product;
		const repoName = this.getRepoName(fetcher.githubRepo);
		const sha8 = fetcher._selectedVersion?.sha256
			? fetcher._selectedVersion.sha8
			: fetcher.installedSha8;
		const versionFolder = versionFolderName(
			fetcher.version,
			fetcher.build,
			sha8,
		);
		const repoDir = path.join(this.browsersDir, repoName);
		const installPath = path.join(repoDir, versionFolder);
		const versionJson = path.join(installPath, "version.json");

		if (fs.existsSync(versionJson)) {
			if (!replace) {
				const installedV = this.findInstalledByBuild(fetcher.build, repoName);
				let changeMsg = "";
				if (installedV && fetcher._selectedVersion) {
					const changes = installedV.getChanges(fetcher._selectedVersion);
					if (changes.length) changeMsg = ` (${changes.join(", ")})`;
				}

				rprint(
					`Version v${fetcher.verstr} already installed${changeMsg}.`,
					"yellow",
				);
				rprint(
					changeMsg
						? "Use --replace to update with the new release."
						: "Use --replace to reinstall.",
					"yellow",
				);
				if (!this.loadConfig().active_version) {
					this.setActive(`browsers/${repoName}/${versionFolder}`);
				}
				return false;
			}
			rprint(`Replacing: ${installPath}`, "yellow");
		}

		const partial = path.join(repoDir, `.${randomUUID().slice(0, 8)}`);
		const replaced = `${partial}.old`;
		const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), `${name}-`));
		const tempFilePath = path.join(tempDir, `${name}.zip`);

		try {
			fs.mkdirSync(partial, { recursive: true });
			for (const entry of fs.readdirSync(repoDir)) {
				if (!entry.startsWith(".")) continue;
				const dir = path.join(repoDir, entry);
				// No stat when its install finishes now.
				const modified = fs.statSync(dir, { throwIfNoEntry: false })?.mtimeMs;
				if (modified && Date.now() - modified > ABANDONED_MS) {
					removeQuietly(dir);
				}
			}

			const pinnedSha = this.pkgman.pins.expectedSha256(
				repoName,
				fetcher.version,
				fetcher.build,
				fetcher.url,
			);
			const tempFileStream = fs.createWriteStream(tempFilePath);
			// finished() listens for the stream's 'error' from the start. Without a
			// listener, a failed write (disk full) is an uncaught 'error' event that
			// kills the process before the catch below can remove the partial
			// install.
			const written = finished(tempFileStream);
			written.catch(() => {}); // awaited below; a download error wins
			try {
				// Through the instance's class, as Python's fetcher.download_file(),
				// so a subclass can override it.
				await (fetcher.constructor as typeof BrowserFetcher).downloadFile(
					tempFileStream,
					fetcher.url,
				);
			} finally {
				tempFileStream.end();
			}
			await written;

			const expectedSha =
				pinnedSha ??
				(fetcher._selectedVersion
					? fetcher._selectedVersion.sha256
					: fetcher.installedSha256);
			verifySha256(tempFilePath, expectedSha, `${title} v${fetcher.verstr}`);

			rprint(`Extracting ${title}: ${installPath}`);
			unzip(tempFilePath, partial);
			// A zip holding one top-level directory installs its contents.
			flattenSingleRoot(partial);

			const metadata = fetcher._selectedVersion
				? fetcher._selectedVersion.toMetadata()
				: {
						version: fetcher.version,
						build: fetcher.build,
						prerelease: fetcher.isPrerelease,
						sha256: fetcher.installedSha256 ?? null,
						created_at: fetcher.installedCreatedAt ?? null,
						interface: fetcher.installedInterface,
					};
			fs.writeFileSync(
				path.join(partial, "version.json"),
				JSON.stringify(metadata),
			);

			makeExecutable(partial, this.pkgman.osName);

			if (replace) {
				try {
					fs.renameSync(installPath, replaced);
				} catch (error) {
					if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
				}
			}
			try {
				fs.renameSync(partial, installPath);
			} catch (error) {
				if (!fs.existsSync(installPath)) throw error;
				// Another install of this build finished first: keep it. Without
				// a version.json it is one an older launcher, which unpacked in
				// place, did not finish.
				if (!fs.existsSync(versionJson)) {
					fs.renameSync(installPath, replaced);
					fs.renameSync(partial, installPath);
				}
			}

			this.setActive(`browsers/${repoName}/${versionFolder}`);

			// Mark the install dir as compatible with this version
			fs.writeFileSync(this.compatFlag, "");

			rprint(`\n${title} v${fetcher.verstr} installed.`, "green");
			rprint(`Path: ${installPath}`, "green");
			return true;
		} catch (error) {
			rprint(`Error: ${error}`, "red");
			throw error;
		} finally {
			removeQuietly(partial);
			fs.rmSync(tempDir, { recursive: true, force: true });
			// If this fails, the old build stays where it is.
			if (fs.existsSync(replaced) && !fs.existsSync(installPath)) {
				fs.renameSync(replaced, installPath);
			}
			removeQuietly(replaced);
		}
	};

	/**
	 * Remove a specific version installation.
	 */
	removeVersion = (versionPath: string): boolean => {
		if (!fs.existsSync(versionPath)) return false;

		rprint(`Removing: ${versionPath}`);
		fs.rmSync(versionPath, { recursive: true, force: true });

		const browsersDir = this.browsersDir;
		const parent = path.dirname(versionPath);
		if (
			fs.existsSync(parent) &&
			parent !== browsersDir &&
			fs.readdirSync(parent).length === 0
		) {
			fs.rmdirSync(parent);
		}
		if (
			fs.existsSync(browsersDir) &&
			fs.readdirSync(browsersDir).length === 0
		) {
			fs.rmdirSync(browsersDir);
		}

		const config = this.loadConfig();
		const relPath = path
			.relative(this.installDir, versionPath)
			.replaceAll(path.sep, "/");
		if (!relPath.startsWith("..") && config.active_version === relPath) {
			const remaining = this.listInstalled();
			config.active_version = remaining.length
				? remaining[0].relativePath
				: null;
			this.saveConfig(config);
		}

		return true;
	};

	/**
	 * Print installed versions as a tree.
	 */
	printTree = (
		showHeader: boolean = true,
		showPaths: boolean = false,
	): void => {
		const installed = this.listInstalled();

		if (!installed.length) {
			rprint("No versions installed.", "yellow");
			rprint(`Run \`${this.product.name} fetch\` to install.`, "yellow");
			return;
		}

		if (showHeader) {
			rprint("Installed versions:\n", "yellow");
		}

		let currentRepo: string | null = null;
		for (let i = 0; i < installed.length; i++) {
			const v = installed[i];
			const isLast =
				i === installed.length - 1 || installed[i + 1].repoName !== v.repoName;

			if (v.repoName !== currentRepo) {
				currentRepo = v.repoName;
				rprint(`${currentRepo}/`, "cyan", false);
				if (showPaths) {
					rprint(
						` -> ${path.join(this.browsersDir, currentRepo)}`,
						"bright_black",
					);
				} else {
					rprint("");
				}
			}

			rprint(`    ${isLast ? "└── " : "├── "}`, undefined, false);
			rprint(
				`v${v.version.fullString}`,
				v.isActive ? "green" : undefined,
				false,
			);
			rprint(
				v.isPrerelease ? " (prerelease)" : " (stable)",
				v.isPrerelease ? "yellow" : "blue",
				false,
			);
			const tag = installedLabel(v);
			if (tag) rprint(` (${tag})`, "bright_black", false);
			if (v.isActive) rprint(" (active)", "green", false);
			rprint("");
		}
	};
}
