/**
 * Which operating system an identity may claim on this machine.
 *
 * TypeScript twin of python/core/src/launcher/identity_os.py. A standard
 * browser renders text, graphics and maths as this machine does, so an identity
 * on another OS contradicts what a page measures. Only a Pro build renders
 * another OS, so a standard launch claims this machine's, and asking for
 * another one is refused unless the caller accepts the leaks.
 */
import * as fs from "node:fs";
import { UnsupportedOSSpoof } from "../exceptions.js";
import { jsOptionSyntax, LeakWarning } from "../warnings.js";
import { buildFile } from "./pkgman.js";
import type { ListOrString } from "./utils.js";

const TITLES: Record<string, string> = {
	windows: "Windows",
	macos: "macOS",
	linux: "Linux",
};

/** A launcher's LauncherWarnings.warningText. */
type WarningText = (key: string, values?: Record<string, unknown>) => string;

/** Whether the browser at `executable` is a Pro build: it ships pro-build.json. */
export function isProBuild(executable: string): boolean {
	return (
		fs
			.statSync(buildFile(executable, "pro-build.json"), {
				throwIfNoEntry: false,
			})
			?.isFile() === true
	);
}

/** The OSes a Pro build renders on a `host` machine: its own, and Windows on Linux. */
export function proRenders(host: string | null | undefined): string[] {
	if (!host) return [];
	return host === "linux" ? [host, "windows"] : [host];
}

/** Throw UnsupportedOSSpoof if any of `names` is another OS than this `host` machine's. */
export function refuseOtherOs(
	names: readonly string[],
	host: string | null | undefined,
	text: WarningText,
): void {
	const other = names.filter((name) => name !== host);
	if (!host || !other.length) return;
	const pro = other.filter((name) => proRenders(host).includes(name));
	throw new UnsupportedOSSpoof(
		jsOptionSyntax(
			text(pro.length ? "cross_os_pro" : "cross_os_unsupported", {
				identity: (pro.length ? pro : other)
					.map((name) => TITLES[name] ?? name)
					.join(" or "),
				host: TITLES[host] ?? host,
			}),
		),
	);
}

/**
 * The OSes a standard launch draws from. `os` is what was asked for, or, with
 * `asked` false, what the other options allow (the OSes a `cpu` runs);
 * `accepted` is that the caller takes the leaks of another OS.
 *
 * With nothing asked it is this machine's. A list that names this machine's OS
 * among others is narrowed to it with a warning, since the caller is happy with
 * any of them; anything else on another OS is refused.
 */
export function standardIdentityOs(
	os: ListOrString | null | undefined,
	host: string | null | undefined,
	text: WarningText,
	accepted: boolean | null | undefined,
	asked = true,
): ListOrString | null | undefined {
	if (!host) return os;
	const names =
		typeof os === "string" ? [os || host] : os?.length ? [...os] : [host];
	if (names.includes(host) && !(asked && accepted)) {
		if (asked && names.some((name) => name !== host))
			LeakWarning.warn(
				text("cross_os_narrowed", { host: TITLES[host] ?? host }),
				false,
			);
		return host;
	}
	if (!accepted) refuseOtherOs(names, host, text);
	return names.length === 1 ? names[0] : names;
}
