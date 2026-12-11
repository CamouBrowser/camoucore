/**
 * Browser package management: this launcher's binding of
 * core/src/launcher/pkgman.ts, which finds, fetches and resolves its builds.
 *
 * TypeScript twin of python/camouwolf/src/pkgman.py.
 */
import * as core from "../../core/src/launcher/pkgman.js";
import { BrowserFetcher, Pkgman } from "../../core/src/launcher/pkgman.js";
import { CONSTRAINTS, LIBRARY_VERSION } from "./__version__.js";
import { PINS } from "./browser-pin.js";
import { CamouwolfNotInstalled } from "./exceptions.js";
import { LOCAL_DATA } from "./paths.js";
import { PRODUCT } from "./product.js";

export {
	GITHUB_TOKEN,
	type ProgressCallback,
	unzip,
	verifySha256,
	webdl,
} from "../../core/src/download.js";
export {
	AvailableVersion,
	BrowserFetcher,
	type BrowserRepoEntry,
	type BrowserVersionConstraint,
	buildFile,
	formatAssetDate,
	type GitHubAsset,
	type GitHubRelease,
	type IncompatibleBuild,
	installedInterface,
	installedPackageVersion,
	makeExecutable,
	Pkgman,
	parseSemver,
	resolvedPlaywrightVersion,
	resolvedPlaywrightVersionRaw,
	resolvedPlaywrightVersionStr,
} from "../../core/src/launcher/pkgman.js";

/** Configuration for a Camouwolf repository (repos.yml). */
export class RepoConfig extends core.RepoConfig {
	static dataDir = LOCAL_DATA;
	static libraryVersion = LIBRARY_VERSION;
}

/** A comparable Camouwolf build version (up to 5 parts). */
export class Version extends core.Version {
	isSupported(): boolean {
		return PKGMAN.isSupported(this);
	}

	/** Read the version from version.json at the given path. */
	static fromPath(dir?: string): Version {
		return PKGMAN.versionFromPath(dir) as Version;
	}

	static buildMinMax(): [Version, Version] {
		return [PKGMAN.versionMin as Version, PKGMAN.versionMax as Version];
	}
}

export const PKGMAN = new Pkgman(PRODUCT, CONSTRAINTS, PINS, {
	notInstalled: CamouwolfNotInstalled,
	RepoConfig,
	Version,
	newFetcher: () => new CamouwolfFetcher().init(),
});

/** Handles fetching and installing Camouwolf. */
export class CamouwolfFetcher extends BrowserFetcher {
	get pkgman(): Pkgman {
		return PKGMAN;
	}
}

export const VERSION_MIN = PKGMAN.versionMin as Version;
export const VERSION_MAX = PKGMAN.versionMax as Version;

/**
 * Seams the Python tests reach with monkeypatch (VERSION_MIN,
 * _resolved_playwright_version, CamouwolfFetcher).
 */
export const pkgmanDeps = PKGMAN.deps;

export const {
	ensureBrowserProfileDir,
	effectiveVersionMin,
	interfaceSupported,
	releaseInterface,
	upgradeMessage,
	incompatibleMessage,
	warnIfPackageOutdated,
	resetOutdatedWarning,
	listAvailableVersions,
	taggedVersions,
	installedVerStr,
	rootInstallSupported,
	getPath,
	launchPath,
	selectedLaunchPath,
} = PKGMAN;

/** Full path to the active camouwolf folder (PKGMAN.browserPath). */
export const camouwolfPath = PKGMAN.browserPath;
/** The active browser, downloaded first when nothing usable is installed. */
export const ensureCamouwolfInstalled = PKGMAN.ensureInstalled;
