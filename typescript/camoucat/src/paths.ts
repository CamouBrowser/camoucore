/**
 * Platform constants, install paths and the bundled data files. A leaf of the
 * module graph: pkgman.ts and multiversion.ts import each other, and both need
 * these values while they are still being evaluated. Binds
 * core/src/launcher/paths.ts.
 */
import { localData } from "../../core/src/data.js";
import {
	dataFileLoader,
	useBrowserForgeDataDir,
} from "../../core/src/launcher/paths.js";
import { PRODUCT } from "./product.js";

export { rprint, style } from "../../core/src/download.js";
export {
	ARCH_MAP,
	OS_MAP,
	OS_NAME,
	userCacheDir,
	userConfigDir,
} from "../../core/src/host.js";

export const INSTALL_DIR: string = PRODUCT.cacheDir;

/**
 * The data files both launchers read. They live in python/camoucat/src/, the one
 * copy in the repo; `pnpm build` copies them into data-files/ beside this module for the npm
 * tarball, so one seed draws one identity in either launcher.
 */
export const DATA_FILES: readonly string[] = [
	"browser-pin.json",
	"essential-fonts.json",
	"fingerprint-presets.json",
	"fingerprint-presets-v150.json",
	"font-bases.json",
	"font-groups.json",
	"fonts.json",
	"fpgen.yml",
	"headless-desktop.json",
	"launcher-constants.json",
	"media-devices.json",
	"pro-release-public-keys.json",
	"repos.yml",
	"voice-manifests.json",
	"voice-uris.json",
	"warnings.yml",
];

/**
 * Where DATA_FILES are read from: data-files/ beside this module in a built
 * package, else python/camoucat/src/ in the repository.
 */
export const LOCAL_DATA: string = localData(import.meta.dirname, "camoucat");

/** A data file (relative to LOCAL_DATA), parsed as YAML or JSON by its extension. */
export const loadDataFile = dataFileLoader(LOCAL_DATA);

/** Values both launchers use, kept in one file (python/camoucat/src/launcher-constants.json). */
export interface LauncherConstants {
	markerFonts: Record<"win" | "mac" | "lin", string[]>;
	windowsLegacyFontFamilies: Record<string, string[]>;
	windowsOfficeLegacyFontFamilies: Record<string, string[]>;
	windows11MarkerFonts: string[];
	plausibleCoreCounts: number[];
	appleSiliconCores: number[];
	x86IntelShare: number;
	cpuIdentityPref: Record<"x86/intel" | "x86/amd" | "arm", number>;
	cpuManufacturers: Record<
		"mac" | "windows" | "linux",
		Record<"x86" | "arm", string[]>
	>;
	intelOnlyCoreCounts: number[];
	appleSiliconPanels: Record<string, [number, number][]>;
	intelMacIgpCores: number[];
	intelMacDgpuExtraCores: number[];
	plausibleDpr: Record<string, number[]>;
	macNoveltyVoices: string[];
	macEloquenceVoices: string[];
	baselineTaskbarHeight: Record<"win" | "mac" | "lin", number>;
	baselineMultiTouchPoints: number;
	recordedWindowChrome: Record<"win" | "mac" | "lin", [number, number]>;
	windowsUiColors: Record<string, string>;
	cachePrefs: Record<string, any>;
	proxyDohPrefs: Record<string, any>;
	windowsBehaviourPrefs: Record<string, any>;
}
export const LAUNCHER_CONSTANTS: Readonly<LauncherConstants> = loadDataFile(
	"launcher-constants.json",
);

/** The look-and-feel prefs a headless Linux identity reads (python/camoucat/src/headless-desktop.json). */
export const HEADLESS_DESKTOP: Readonly<{
	lin: { prefs: Record<string, string | number | boolean> };
}> = loadDataFile("headless-desktop.json");

useBrowserForgeDataDir(PRODUCT);

export { OS_ARCH_MATRIX } from "../../core/src/launcher/pkgman.js";

/** The executable a build launches, by OS (Product.launchFiles). */
export const LAUNCH_FILE: Record<string, string> = PRODUCT.launchFiles;
