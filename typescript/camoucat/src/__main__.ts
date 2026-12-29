#!/usr/bin/env node
/**
 * The `camoucat` CLI: this launcher's binding of core/src/launcher/cli.ts.
 *
 * TypeScript twin of python/camoucat/src/__main__.py.
 */
// First: fail with the Node.js floor before any module needs it.
import "./node-floor.js";
import { type Command, Option } from "commander";
import { rprint } from "../../core/src/download.js";
import { BrowserUpdate, Cli, fail } from "../../core/src/launcher/cli.js";
import { LIBRARY_VERSION } from "./__version__.js";
import {
	type InstalledVersion,
	loadConfig,
	saveConfig,
} from "./multiversion.js";
import { buildFile, CamoucatFetcher, launchPath, PKGMAN } from "./pkgman.js";
import type { ProBuild } from "./pro.js";
import { PRODUCT } from "./product.js";

/** Checks & updates Camoucat. */
export class CamoucatUpdate extends BrowserUpdate(CamoucatFetcher) {}

/** The channel `camoucat fetch pro` chooses: Camoucat Pro's published releases. */
const PRO_CHANNEL = "pro/stable";

/** The browser a launch would run: the option, CAMOUCAT_EXECUTABLE_PATH, then the active install. */
function activeExecutable(executablePath?: string): string {
	return (
		executablePath ||
		(PRODUCT.getenv("EXECUTABLE_PATH") ?? "").trim() ||
		launchPath(PKGMAN.browserPath())
	);
}

/** The Pro build a launch would run, or null when it is not a Pro build. */
async function activeProBuild(): Promise<ProBuild | null> {
	const { readBuild } = await import("./pro.js");
	let executable: string;
	try {
		executable = activeExecutable();
	} catch {
		return null;
	}
	return readBuild(buildFile(executable, "pro-build.json"));
}

/**
 * `camoucat fetch pro [version]`: install a Camoucat Pro release and make it
 * the chosen build, the newest one or `version`.
 */
async function fetchPro(version?: string): Promise<void> {
	const pro = await import("./pro.js");
	pro.requireKey(`\`${PRODUCT.name} fetch pro\``);
	const { fetchRelease } = await import("./pro-update.js");
	let installed: InstalledVersion;
	try {
		installed = await fetchRelease(version ?? null, await activeProBuild());
	} catch (e) {
		fail(e instanceof Error ? e.message : String(e));
	}
	const config = loadConfig();
	delete config.pinned_sha;
	delete config.pinned;
	// In one save: until the channel is chosen, a published launcher's pin decides
	// what launches, and setActive() writes nothing.
	config.channel = PRO_CHANNEL;
	config.active_version = installed.relativePath;
	if (version) config.pinned = version;
	saveConfig(config);
}

/** login, logout and pro: Camoucat Pro on this machine. */
function proCommands(program: Command): void {
	const { name, title } = PRODUCT;
	program
		.command("login")
		.description(`Sign in to ${title} Pro on this machine`)
		.action(async () => {
			const pro = await import("./pro.js");
			// The key is for the API the installed Pro build leases from.
			const build = await activeProBuild();
			if (
				build === null &&
				!(pro.readEnv(pro.API_ENV) ?? "").trim() &&
				!pro.hasKey()
			) {
				console.error(`${title} Pro sign-in is not open yet. ${pro.WAITLIST}`);
				process.exitCode = 1;
				return;
			}
			const signedIn = await pro.login(undefined, undefined, build);
			rprint(
				`Signed in to ${signedIn.account.name} as ${signedIn.user.github_login}. ` +
					`The key is stored in ${signedIn.path}.`,
				"green",
			);
		});

	program
		.command("logout")
		.description(`Delete the ${title} Pro key stored on this machine`)
		.action(async () => {
			const { forgetKey } = await import("./pro.js");
			const forgotten = forgetKey();
			if (forgotten === null) {
				rprint(`No ${title} Pro key is stored on this machine.`, "yellow");
				return;
			}
			rprint(
				`Deleted ${forgotten} from this machine. It stays valid until you revoke it ` +
					`in the ${title} Pro dashboard.`,
				"green",
			);
		});

	program
		.command("pro")
		.description(`Check ${title} Pro on this machine`)
		.option(
			"--activate",
			"Mint a lease for the local Pro build, report what it grants, and release it.",
		)
		.option(
			"--executable-path <path>",
			`The Pro build's executable. Defaults to ${PRODUCT.envVar("EXECUTABLE_PATH")}, then the active install.`,
		)
		.addOption(
			new Option(
				"--os <os>",
				"The identity OS to lease for. Defaults to this machine's.",
			).choices(["windows", "macos", "linux"]),
		)
		.action(async (opts, command: Command) => {
			if (!opts.activate) {
				command.help();
			}
			const pro = await import("./pro.js");
			pro.requireKey(`\`${name} pro --activate\``);
			let executable: string;
			try {
				executable = activeExecutable(opts.executablePath);
			} catch (error) {
				console.log(
					`[FAIL] no ${title} Pro build: ${(error as Error).message}`,
				);
				process.exitCode = 1;
				return;
			}
			const osCode = Object.entries(pro.TARGET_OS).find(
				([, osName]) => osName === (opts.os ?? pro.HOST_OS),
			)?.[0] as string;
			const verified = await pro.activate(
				buildFile(executable, "pro-build.json"),
				osCode,
			);
			if (!verified) process.exitCode = 1;
		});
}

export const CLI = new Cli(PKGMAN, {
	libraryVersion: LIBRARY_VERSION,
	update: CamoucatUpdate,
	exampleVersion: "135.0-beta.25",
	browser: async () => (await import("./sync_api.js")).Camoucat,
	launchServer: async () => (await import("./server.js")).launchServer,
	virtualGpu: async () => (await import("./gpudisplay.js")).VIRTUAL_GPU,
	// The inspector's own cursor is enough.
	testConfig: { showcursor: false },
	fetchNamed: { pro: fetchPro },
	extraCommands: proCommands,
});

void CLI.run(process.argv);
