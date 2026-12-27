/**
 * A launcher's warning messages, and its FallbackWarning.
 *
 * TypeScript twin of python/core/src/launcher/_warnings.py. The messages both
 * launchers give are worded once, in python/core/src/launcher/warnings.yml,
 * with `{title}` where the launcher's title goes; a launcher's own are in its
 * warnings.yml. LauncherWarnings loads both into one record. The warning
 * channel (warn, recordWarnings, LeakWarning) is camoucore's, so one recorder
 * sees the core's warnings and every launcher's.
 */
import * as os from "node:os";
import { loadDataFile } from "../data.js";
import { BrowserNotInstalled } from "../exceptions.js";
import type { Product } from "../product.js";
import { warn } from "../warnings.js";
import { wrapperVersion } from "./pkgman.js";

/** What a launcher's messages come from, beyond its Product. */
export interface LauncherWarningsDeps {
	/** The launcher's own warnings.yml. */
	loadOwn: () => Record<string, string>;
	/** The launcher's pkgman.installedVerStr. */
	installedVersion: () => string;
	/** camoucore's version (LIBRARY_VERSION). */
	libraryVersion: string;
}

/** One launcher's messages, and what its warnings report about it. */
export class LauncherWarnings {
	private data: Record<string, string> | undefined;

	constructor(
		readonly product: Product,
		private readonly deps: LauncherWarningsDeps,
	) {}

	/** Every message the launcher gives, loaded once. */
	loadWarnings = (): Record<string, string> => {
		if (this.data) return this.data;
		const shared: Record<string, string> = {};
		for (const [key, message] of Object.entries(
			loadDataFile<Record<string, string>>("launcher/warnings.yml"),
		))
			shared[key] = message.replaceAll("{title}", this.product.title);
		const own = this.deps.loadOwn();
		const overlap = Object.keys(own).filter((key) => key in shared);
		if (overlap.length)
			throw new Error(
				`${this.product.name} words messages camoucore already words: ${overlap.sort().join(", ")}`,
			);
		this.data = { ...shared, ...own };
		return this.data;
	};

	/** A message with its {name} fields filled, as Python's str.format fills them. */
	warningText = (key: string, values: Record<string, unknown> = {}): string =>
		this.loadWarnings()[key].replace(/\{(\w+)\}/g, (field, name: string) =>
			name in values ? String(values[name]) : field,
		);

	browserVersion = (): string => {
		try {
			return this.deps.installedVersion();
		} catch (error) {
			if (error instanceof BrowserNotInstalled) return "not installed";
			throw error;
		}
	};

	/**
	 * The FallbackWarning message: what failed, and a block of versions and
	 * the error for the user to paste into an issue.
	 */
	fallback = (
		what: string,
		instead: string,
		error: unknown,
		identity?: string | null,
	): string => {
		const wrapper = wrapperVersion(this.product);
		const lines = [
			...(wrapper ? [`${this.product.name}: ${wrapper} (npm)`] : []),
			`camoucore: ${this.deps.libraryVersion} (npm)`,
			`browser: ${this.browserVersion()}`,
			`os: ${os.type()}-${os.release()}-${os.arch()}`,
			`node: ${process.versions.node}`,
			`error: ${error instanceof Error ? `${error.name}: ${error.message}` : String(error)}`,
		];
		if (identity) lines.push(`identity: ${identity}`);
		const values: Record<string, string> = {
			what,
			instead,
			report: lines.map((line) => `    ${line}`).join("\n"),
		};
		return this.loadWarnings().fallback.replace(
			/\{(what|instead|report)\}/g,
			(_, key: string) => values[key],
		);
	};
}

/**
 * Emitted when part of an identity could not be drawn and a substitute was
 * used. Each launcher subclasses it with its `messages`.
 */
export class FallbackWarning extends Error {
	static messages: LauncherWarnings;

	constructor(message: string) {
		super(message);
		this.name = "FallbackWarning";
	}

	/**
	 * Warns that `what` failed with `error` and the identity uses `instead`,
	 * with a block of versions and the error for the user to paste into an issue.
	 */
	static warn(
		what: string,
		instead: string,
		error: unknown,
		identity?: string | null,
	): void {
		warn(
			// `this` is the launcher's subclass, whose messages these are.
			// biome-ignore lint/complexity/noThisInStatic: FallbackWarning's own messages are unset
			this.messages.fallback(what, instead, error, identity),
			"FallbackWarning",
		);
	}
}
