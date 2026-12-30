/**
 * The browser build a copy of a launcher was released with.
 *
 * Twin of python/core/src/launcher/browser_pin.py, reading the same
 * `browser-pin.json` (a launcher DATA_FILES entry). Every published package is
 * stamped with the one browser release built from the same sources; by default
 * the launcher fetches and launches exactly that build. An explicit user
 * choice (`<launcher> set ...`) is kept, with a warning at launch. A
 * development checkout carries `{}` and pins nothing; an empty browser
 * repository pin never hides a driver pin that names a build (pinFile()).
 *
 * The browser repository's pin wins: its `<launcher>` npm package depends on
 * exactly one release of this driver and ships `<launcher>_pin/browser-pin.json`
 * (exported at that subpath), naming the browser released with it; a wrapper
 * published under one of the launcher's aliases ships `<alias>_pin`. Without
 * that package the driver reads the launcher's own file, which camoucore's
 * release stamps with the browser its CI tested.
 */

import * as fs from "node:fs";
import { createRequire } from "node:module";
import { CorruptedDownload } from "../exceptions.js";
import type { Product } from "../product.js";
import { warn } from "../warnings.js";

export interface BrowserPin {
	tag: string;
	repo: string;
	repoName: string;
	version: string;
	build: string;
	/** Release file name: its sha256, taken when the package was released. */
	sha256?: Record<string, string>;
}

/** `<browser version>-<build>`, the form `<launcher> set` and the cache use. */
export function pinSpec(pin: BrowserPin): string {
	return `${pin.version}-${pin.build}`;
}

/** The pin in `file`, or null for an empty, unreadable or missing one. */
export function readPin(file: string): BrowserPin | null {
	// biome-ignore lint/suspicious/noExplicitAny: parsed JSON
	let data: any;
	try {
		data = JSON.parse(fs.readFileSync(file, "utf-8"));
	} catch {
		return null;
	}
	if (!data?.tag) return null;
	return {
		tag: data.tag,
		repo: String(data.repo),
		repoName: String(data.repo_name).toLowerCase(),
		version: String(data.version),
		build: String(data.build),
		sha256: data.sha256 ?? undefined,
	};
}

/** Whether the user chose a channel or a build themselves. */
export function isExplicitChoice(config: {
	channel?: string;
	pinned?: string;
}): boolean {
	return Boolean(config.channel || config.pinned);
}

export function pinMatches(
	pin: BrowserPin,
	repoName: string,
	version: string,
	build: string,
): boolean {
	return (
		repoName.toLowerCase() === pin.repoName &&
		version === pin.version &&
		build === pin.build
	);
}

/** One launcher's pin: where it is read from, and its once-per-process warning. */
export class BrowserPins {
	/** Test seam, like pkgmanDeps: where the pin is read from. */
	readonly deps: {
		/** The driver's own pin, read without the browser repository's package. */
		file: string;
		/** Where the browser repository's package is resolved from. */
		resolveFrom: string;
	};
	/**
	 * The browser repository's pin, in its wrapper:
	 * `<name>/<name>_pin/browser-pin.json` for the launcher's name and each
	 * alias.
	 */
	readonly wrapperPins: readonly string[];
	private warned = false;

	constructor(
		readonly product: Product,
		file: string,
		resolveFrom: string,
	) {
		this.deps = { file, resolveFrom };
		this.wrapperPins = [product.name, ...product.aliases].map(
			(name) => `${name}/${name}_pin/browser-pin.json`,
		);
	}

	/**
	 * The browser repository's pin when its package is installed and pins a
	 * build, else the driver's; with wrappers for more than one of the
	 * launcher's names installed, the first in wrapperPins that names a
	 * build. An empty `<launcher>_pin` (`{}`) is a development copy of the
	 * browser repository, not a choice to run unpinned: it never hides a driver pin that names a build, which made the
	 * browser repository's CI fetch the stable channel instead of the release
	 * it stamped into the driver (camoucat#1186; twin of browser_pin.py).
	 */
	pinFile = (): string => {
		const require = createRequire(this.deps.resolveFrom);
		const wrappers = this.wrapperPins.flatMap((pin) => {
			try {
				const file = require.resolve(pin);
				return fs.statSync(file).isFile() ? [file] : [];
			} catch {
				// Not installed, or it does not export the pin.
				return [];
			}
		});
		const stamped = wrappers.find((file) => readPin(file) !== null);
		if (stamped) return stamped;
		if (wrappers.length && readPin(this.deps.file) === null) return wrappers[0];
		return this.deps.file;
	};

	/** The stamped pin (pinFile()), or null for an unpinned (development) copy. */
	loadPin = (file: string = this.pinFile()): BrowserPin | null => readPin(file);

	/** The package pin, unless the user explicitly chose otherwise. */
	effectivePin = (config: {
		channel?: string;
		pinned?: string;
	}): BrowserPin | null => {
		const pin = this.loadPin();
		return pin && !isExplicitChoice(config) ? pin : null;
	};

	/**
	 * The sha256 the paired build's download at `url` must have, or null for a
	 * build this package is not paired with.
	 *
	 * GitHub's own digest follows the file, so it cannot tell that a release
	 * file was replaced. The pin can, and a pin without it is refused.
	 */
	expectedSha256 = (
		repoName: string,
		version: string,
		build: string,
		url: string,
	): string | null => {
		const pin = this.loadPin();
		if (pin === null || !pinMatches(pin, repoName, version, build)) return null;
		const name = new URL(url).pathname.split("/").pop() as string;
		const sha256 = pin.sha256?.[name];
		if (!sha256) {
			throw new CorruptedDownload(
				`This ${this.product.name} package carries no sha256 for ${name}, so the download ` +
					"cannot be checked. Installation aborted.",
			);
		}
		return sha256;
	};

	/** Warn once when an explicitly chosen build is not the one this library pairs with. */
	warnIfUnpaired = (repoName: string, version: string, build: string): void => {
		const pin = this.loadPin();
		if (
			this.warned ||
			pin === null ||
			pinMatches(pin, repoName, version, build)
		) {
			return;
		}
		this.warned = true;
		const name = this.product.name;
		warn(
			`Launching ${repoName.toLowerCase()} ${version}-${build}, which you selected explicitly. ` +
				`This ${name} release was built and tested with ${pin.repoName} ${pinSpec(pin)} ` +
				`(${pin.tag}); other builds may not be compatible. ` +
				`Run \`${name} set --release\` to go back to the paired build.`,
		);
	};

	/** Test hook: forget that the warning was already issued. */
	resetUnpairedWarning = (): void => {
		this.warned = false;
	};
}
