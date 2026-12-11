/**
 * Camouwolf's warning messages and its FallbackWarning: this launcher's binding of
 * core/src/launcher/warnings.ts. TypeScript twin of python/camouwolf/src/_warnings.py.
 * The warning channel (warn, recordWarnings, LeakWarning) is camoucore's, so
 * one recorder sees the core's warnings and this launcher's.
 */
import {
	FallbackWarning as LauncherFallbackWarning,
	LauncherWarnings,
} from "../../core/src/launcher/warnings.js";
import { LIBRARY_VERSION } from "./__version__.js";
import { loadDataFile } from "./paths.js";
import { installedVerStr } from "./pkgman.js";
import { PRODUCT } from "./product.js";

export {
	LeakWarning,
	type RecordedWarning,
	recordWarnings,
	warn,
} from "../../core/src/warnings.js";

export const MESSAGES = new LauncherWarnings(PRODUCT, {
	loadOwn: () => loadDataFile<Record<string, string>>("warnings.yml"),
	installedVersion: () => installedVerStr(),
	libraryVersion: LIBRARY_VERSION,
});

export const { loadWarnings, warningText } = MESSAGES;

/**
 * Emitted when part of an identity could not be drawn and a substitute was used.
 */
export class FallbackWarning extends LauncherFallbackWarning {
	static override messages = MESSAGES;
}
