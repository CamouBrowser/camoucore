/**
 * Logins from the person's password manager, read through its own
 * command-line tool, so the server signs in with them the way the person's
 * browser extension would: the agent names the field, and the username,
 * password and one-time code go from the manager into the page without
 * passing through the conversation.
 */
import { execFile } from "node:child_process";

/** A login as listed: nothing in it is secret. */
export interface VaultLogin {
	id: string;
	username: string;
	/** The sites it is for, as the manager stores them. */
	urls: string[];
}

export interface Credentials {
	username: string;
	password: string;
	/** The current one-time code, where the login has one. */
	otp?: string;
}

export interface Vault {
	/** The manager's name, for messages. */
	readonly title: string;
	logins(): Promise<VaultLogin[]>;
	credentials(id: string): Promise<Credentials>;
}

/** Long enough for the manager to ask the person to unlock it. */
const UNLOCK_TIMEOUT_MS = 120_000;

/**
 * Runs a manager's CLI and returns what it printed. A failure carries its
 * stderr only: stdout is where credentials come out, and an error message
 * goes back to the agent.
 */
function run(
	title: string,
	unlockHint: string,
	program: string,
	args: string[],
): Promise<string> {
	return new Promise((resolve, reject) => {
		execFile(
			program,
			args,
			{ timeout: UNLOCK_TIMEOUT_MS, maxBuffer: 64 * 1024 * 1024 },
			(error, stdout, stderr) => {
				if (!error) return resolve(stdout);
				const code = (error as NodeJS.ErrnoException).code;
				if (code === "ENOENT") {
					return reject(
						new Error(
							`${title}'s command-line tool, ${program}, is not installed.`,
						),
					);
				}
				const said = String(stderr).trim().split("\n")[0] || error.message;
				reject(new Error(`${title} refused: ${said}. ${unlockHint}`));
			},
		);
	});
}

function parse<T>(title: string, text: string): T {
	try {
		return JSON.parse(text) as T;
	} catch {
		// Not the text itself: it may hold a credential.
		throw new Error(`${title} printed something that is not JSON.`);
	}
}

/** 1Password, through `op`: its app unlocks it, or `op signin`. */
export function onePassword(program = "op"): Vault {
	const title = "1Password";
	const hint =
		"Unlock the 1Password app (Settings > Developer > Integrate with 1Password CLI) or run `op signin`, then try again.";
	const op = (args: string[]) => run(title, hint, program, args);
	return {
		title,
		async logins() {
			const items = parse<
				{
					id: string;
					additional_information?: string;
					urls?: { href: string }[];
				}[]
			>(
				title,
				await op(["item", "list", "--categories", "Login", "--format", "json"]),
			);
			return items.map((item) => ({
				id: item.id,
				// What 1Password lists under a login's title: its username.
				username: item.additional_information ?? "",
				urls: (item.urls ?? []).map((url) => url.href),
			}));
		},
		async credentials(id) {
			const item = parse<{
				fields?: {
					purpose?: string;
					type?: string;
					value?: string;
					totp?: string;
				}[];
			}>(title, await op(["item", "get", id, "--reveal", "--format", "json"]));
			const fields = item.fields ?? [];
			const password = fields.find(
				(field) => field.purpose === "PASSWORD",
			)?.value;
			if (!password) throw new Error(`That ${title} login has no password.`);
			return {
				username:
					fields.find((field) => field.purpose === "USERNAME")?.value ?? "",
				password,
				otp: fields.find((field) => field.type === "OTP")?.totp,
			};
		},
	};
}

/** Bitwarden, through `bw`: `bw unlock` gives the BW_SESSION the server must inherit. */
export function bitwarden(program = "bw"): Vault {
	const title = "Bitwarden";
	const hint =
		"Run `bw unlock` and start the server with the BW_SESSION it prints, then try again.";
	const bw = (args: string[]) => run(title, hint, program, args);
	type Item = {
		id: string;
		type: number;
		login?: {
			username?: string | null;
			password?: string | null;
			totp?: string | null;
			uris?: { uri: string }[] | null;
		};
	};
	const LOGIN = 1;
	return {
		title,
		async logins() {
			const items = parse<Item[]>(title, await bw(["list", "items"]));
			return items
				.filter((item) => item.type === LOGIN && item.login)
				.map((item) => ({
					id: item.id,
					username: item.login?.username ?? "",
					urls: (item.login?.uris ?? []).map((uri) => uri.uri),
				}));
		},
		async credentials(id) {
			const item = parse<Item>(title, await bw(["get", "item", id]));
			const password = item.login?.password;
			if (!password) throw new Error(`That ${title} login has no password.`);
			return {
				username: item.login?.username ?? "",
				password,
				otp: item.login?.totp
					? (await bw(["get", "totp", id])).trim()
					: undefined,
			};
		},
	};
}

/**
 * Any other manager, through a program of the person's own: `<program> list`
 * prints a JSON array of `{ id, username, urls }`, and `<program> get <id>`
 * prints `{ username, password, otp? }`.
 */
export function execVault(program: string): Vault {
	const title = program;
	const hint = "Check that it is unlocked, then try again.";
	return {
		title,
		async logins() {
			const items = parse<VaultLogin[]>(
				title,
				await run(title, hint, program, ["list"]),
			);
			if (!Array.isArray(items))
				throw new Error(`${title} list printed no JSON array.`);
			return items.map((item) => ({
				id: String(item.id),
				username: item.username ?? "",
				urls: item.urls ?? [],
			}));
		},
		async credentials(id) {
			const found = parse<Credentials>(
				title,
				await run(title, hint, program, ["get", id]),
			);
			if (!found?.password)
				throw new Error(`That ${title} login has no password.`);
			return {
				username: found.username ?? "",
				password: found.password,
				otp: found.otp || undefined,
			};
		},
	};
}

/** The manager `--password-manager` names: `1password`, `bitwarden` or `exec:<program>`. */
export function vaultFor(name: string): Vault {
	if (name === "1password") return onePassword();
	if (name === "bitwarden") return bitwarden();
	if (name.startsWith("exec:") && name.length > 5)
		return execVault(name.slice(5));
	throw new Error(
		`--password-manager ${name} is not one of 1password, bitwarden or exec:<program>.`,
	);
}

/**
 * Whether a login saved for `saved` may be filled in a frame at `url`: the
 * same host or a subdomain of it, as the managers' own extensions match, on
 * https (or http where the login was saved for http), and on its port when
 * it names one. A saved site without a scheme is https.
 */
export function loginMatches(saved: string, url: string): boolean {
	let site: URL;
	let page: URL;
	try {
		site = new URL(
			/^[a-z][a-z0-9+.-]*:\/\//i.test(saved) ? saved : `https://${saved}`,
		);
		page = new URL(url);
	} catch {
		return false;
	}
	if (!["http:", "https:"].includes(site.protocol)) return false;
	if (page.protocol !== "https:" && page.protocol !== site.protocol)
		return false;
	if (site.port && site.port !== page.port) return false;
	return (
		page.hostname === site.hostname ||
		page.hostname.endsWith(`.${site.hostname}`)
	);
}
