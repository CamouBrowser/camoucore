/**
 * Manager for handling multiple Camouwolf versions side by side: this
 * launcher's binding of core/src/launcher/multiversion.ts.
 *
 * TypeScript twin of python/camouwolf/src/multiversion.py.
 */
import type { LauncherConfig } from "../../core/src/launcher/multiversion.js";
import { PKGMAN } from "./pkgman.js";

export {
	type CachedVersion,
	findInstall,
	InstalledVersion,
	installedLabel,
	type LauncherConfig,
	latestPerBuild,
	Multiversion,
	type RepoCache,
} from "../../core/src/launcher/multiversion.js";

/** This launcher's config.json. */
export type CamouwolfConfig = LauncherConfig;

export const MULTIVERSION = PKGMAN.multiversion;

export const BROWSERS_DIR: string = MULTIVERSION.browsersDir;
export const CONFIG_FILE: string = MULTIVERSION.configFile;
export const REPO_CACHE_FILE: string = MULTIVERSION.repoCacheFile;
export const COMPAT_FLAG: string = MULTIVERSION.compatFlag;

export const {
	removeIncompatibleData,
	loadConfig,
	getDefaultChannel,
	saveConfig,
	loadRepoCache,
	saveRepoCache,
	listInstalled,
	getActivePath,
	setActive,
	findInstalledVersion,
	installVersioned,
	removeVersion,
	printTree,
} = MULTIVERSION;
