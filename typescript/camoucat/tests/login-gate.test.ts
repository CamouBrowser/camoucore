/**
 * `camoucat login` before Camoucat Pro opens: without a Pro key, a Pro build
 * or a Pro API it says where the waitlist is; with any of them it signs in.
 * `camoucat logout` is never gated. Twin of the command tests in
 * python/camoucat/tests/test_pro_gate.py.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const WAITLIST =
	"We will be launching soon! Please join the waitlist here: camoubrowser.com";
const KEY = `cfp_live_${"k".repeat(43)}`;
const VARIABLES = [
	"XDG_CACHE_HOME",
	"XDG_CONFIG_HOME",
	"CAMOUCAT_PRO_API",
	"CAMOUCAT_PRO_KEY",
	"CAMOUFOX_PRO_API",
	"CAMOUFOX_PRO_KEY",
	"CAMOUCAT_EXECUTABLE_PATH",
	"CAMOUFOX_EXECUTABLE_PATH",
];

let tmp: string;
let saved: Record<string, string | undefined>;
let savedArgv: string[];
let signIns: number;

beforeEach(() => {
	tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucat-login-"));
	saved = Object.fromEntries(
		VARIABLES.map((name) => [name, process.env[name]]),
	);
	savedArgv = process.argv;
	for (const name of VARIABLES) delete process.env[name];
	// Nothing is installed here, so no Pro build is either, and no key is stored.
	process.env.XDG_CACHE_HOME = path.join(tmp, "cache");
	process.env.XDG_CONFIG_HOME = path.join(tmp, "config");
	signIns = 0;
	vi.resetModules();
	vi.doMock("../src/pro.js", async (load) => ({
		...(await load<typeof import("../src/pro.js")>()),
		login: async () => {
			signIns += 1;
			return {
				account: { name: "acct" },
				user: { github_login: "someone" },
				path: "/x",
			};
		},
	}));
});

afterEach(() => {
	for (const [name, value] of Object.entries(saved)) {
		if (value === undefined) delete process.env[name];
		else process.env[name] = value;
	}
	process.argv = savedArgv;
	process.exitCode = undefined;
	vi.doUnmock("../src/pro.js");
	vi.restoreAllMocks();
	fs.rmSync(tmp, { recursive: true, force: true });
});

/** Run a camoucat command that ends without fetching; what it printed. */
async function camoucat(...args: string[]): Promise<string> {
	let output = "";
	const record = (chunk: unknown) => {
		output += String(chunk);
		return true;
	};
	vi.spyOn(process.stdout, "write").mockImplementation(record);
	vi.spyOn(process.stderr, "write").mockImplementation(record);
	vi.spyOn(console, "error").mockImplementation((line) => record(`${line}\n`));
	process.argv = ["node", "camoucat", ...args];
	await import("../src/__main__.js");
	await vi.waitFor(() => {
		if (process.exitCode === undefined && !/\S/.test(output))
			throw new Error("still running");
	}, 15_000);
	await new Promise((resolve) => setTimeout(resolve, 20));
	vi.restoreAllMocks();
	return output;
}

it("login says where the waitlist is, and signs in to nothing", async () => {
	const output = await camoucat("login");
	expect(process.exitCode).toBe(1);
	expect(output).toContain("Camoucat Pro sign-in is not open yet.");
	expect(output.split(/\s+/).join(" ")).toContain(WAITLIST);
	expect(signIns).toBe(0);
});

it.each([
	["a Pro API", "CAMOUCAT_PRO_API", "https://api.example.com"],
	["the old name's Pro API", "CAMOUFOX_PRO_API", "https://api.example.com"],
	["a Pro key", "CAMOUCAT_PRO_KEY", KEY],
])("login signs in with %s", async (_, name, value) => {
	process.env[name] = value;
	const output = await camoucat("login");
	expect(process.exitCode ?? 0).toBe(0);
	expect(signIns).toBe(1);
	expect(output).not.toContain(WAITLIST);
});

it("logout is never gated", async () => {
	const output = await camoucat("logout");
	expect(process.exitCode ?? 0).toBe(0);
	expect(output).toContain("No Camoucat Pro key is stored on this machine.");
	expect(output).not.toContain(WAITLIST);
});

it("pro --activate without a key is the waitlist", async () => {
	const output = await camoucat("pro", "--activate");
	expect(output.split(/\s+/).join(" ")).toContain(
		"`camoucat pro --activate` needs a Camoucat Pro key",
	);
	expect(output.split(/\s+/).join(" ")).toContain(WAITLIST);
});
