/**
 * The launcher using camoucore, and the engine it drives.
 *
 * TypeScript twin of python/core/src/product.py. Every engine-specific
 * choice in the core reads these; core code never names a launcher.
 */
import { userCacheDir } from "./host.js";

export interface Engine {
	readonly name: "firefox" | "chromium";
	/** How messages name the engine: "Firefox". */
	readonly title: string;
	/**
	 * Xvfb's screen for headless="virtual" until the launcher fits it to the
	 * identity. Firefox's window size is spoofed, so a 1x1 root is enough;
	 * Chromium's window is real and has to fit on the display.
	 */
	readonly virtualScreen: string;
	/**
	 * The executable a build launches, by OS, for a browser named {name}. On
	 * Linux Firefox's `{name}` is a shell script that execs `{name}-bin`.
	 */
	readonly launchFiles: Readonly<Record<"win" | "mac" | "lin", string>>;
	/**
	 * The directory, relative to HOME, the browser probes on Linux at startup
	 * even when given a profile: Firefox's application directory, Chromium's
	 * configuration directory.
	 */
	readonly linuxProfileDir: string;
}

export const FIREFOX: Engine = {
	name: "firefox",
	title: "Firefox",
	virtualScreen: "1x1x24",
	launchFiles: { win: "{name}.exe", mac: "../MacOS/{name}", lin: "{name}-bin" },
	linuxProfileDir: ".{name}",
};
export const CHROMIUM: Engine = {
	name: "chromium",
	title: "Chromium",
	virtualScreen: "3840x2160x24",
	launchFiles: { win: "{name}.exe", mac: "../MacOS/{name}", lin: "{name}" },
	linuxProfileDir: ".config/{name}",
};

export class Product {
	constructor(
		/** The package and cache name: "camoufox", "camouwolf". */
		readonly name: string,
		/** The name in messages: "Camoufox", "Camouwolf". */
		readonly title: string,
		readonly engine: Engine,
		/**
		 * Other names the launcher is published under, each exported from
		 * the launcher's own files (camoucore/<alias>), with a browser
		 * repository wrapper of its own.
		 */
		readonly aliases: readonly string[] = [],
	) {}

	/**
	 * The executable a build launches, by OS, relative to its install (on
	 * macOS, to the app bundle's Contents/Resources).
	 */
	get launchFiles(): Record<string, string> {
		return Object.fromEntries(
			Object.entries(this.engine.launchFiles).map(([os, file]) => [
				os,
				file.replaceAll("{name}", this.name),
			]),
		);
	}

	/** The app bundle a macOS build installs: Camoufox.app. */
	get macApp(): string {
		return `${this.title}.app`;
	}

	get cacheDir(): string {
		return userCacheDir(this.name);
	}

	/** This launcher's name for an environment variable: CAMOUWOLF_<key>. */
	envVar(key: string): string {
		return `${this.name.toUpperCase()}_${key}`;
	}

	getenv(key: string): string | undefined {
		return process.env[this.envVar(key)];
	}
}
