/**
 * The launcher using camoucore, and the engine it drives.
 *
 * TypeScript twin of python/core/src/product.py. Every engine-specific
 * choice in the core reads these; core code never names a launcher.
 */
import fs from "node:fs";
import { userCacheDir, userConfigDir } from "./host.js";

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
		/** The package and cache name: "camoucat", "camouwolf". */
		readonly name: string,
		/** The name in messages: "Camoucat", "Camouwolf". */
		readonly title: string,
		readonly engine: Engine,
		/**
		 * The names the launcher had before ("camoufox"), still accepted: each
		 * is exported from the launcher's own files (camoucore/<alias>), with a
		 * browser repository wrapper of its own, and whatever is named after
		 * the launcher (an environment variable, the install and config
		 * folders, a build's binary and app bundle) is still found under it,
		 * the new name first.
		 */
		readonly aliases: readonly string[] = [],
	) {}

	/** The launcher's name, then its aliases. */
	get names(): string[] {
		return [this.name, ...this.aliases];
	}

	/**
	 * The launcher under each alias: what a build made before the rename is
	 * named after (its binary, its app bundle).
	 */
	get aliasProducts(): Product[] {
		return this.aliases.map(
			(alias) =>
				new Product(
					alias,
					alias.charAt(0).toUpperCase() + alias.slice(1),
					this.engine,
				),
		);
	}

	/**
	 * The launcher's folder under `base`: its own name's, unless that does not
	 * exist and an alias's does, so an install made before a rename is still
	 * found and used.
	 */
	private userDir(base: (name: string) => string): string {
		for (const name of this.names) {
			if (fs.existsSync(base(name))) return base(name);
		}
		return base(this.name);
	}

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

	/** The app bundle a macOS build installs: Camoucat.app. */
	get macApp(): string {
		return `${this.title}.app`;
	}

	/** Where the browser is installed (userDir). */
	get cacheDir(): string {
		return this.userDir(userCacheDir);
	}

	/** Where the user's defaults file is (userDir). */
	get configDir(): string {
		return this.userDir(userConfigDir);
	}

	/** This launcher's name for an environment variable: CAMOUCAT_<key>. */
	envVar(key: string): string {
		return `${this.name.toUpperCase()}_${key}`;
	}

	/**
	 * The environment variable `key`, under the launcher's name or, when that
	 * is not set, an alias's (CAMOUFOX_<key>).
	 */
	getenv(key: string): string | undefined {
		for (const name of this.names) {
			const value = process.env[`${name.toUpperCase()}_${key}`];
			if (value !== undefined) return value;
		}
		return undefined;
	}
}
