/** The password managers' CLIs, read through stand-ins that print what the real ones do. */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { describe, expect, it } from "vitest";

import {
	bitwarden,
	execVault,
	loginMatches,
	onePassword,
	vaultFor,
} from "../../src/mcp/vaults.js";

/**
 * A program that prints `outputs[args joined by spaces]` to stdout, or fails
 * with stderr and a stdout that holds a password, as a CLI might.
 */
function program(outputs: Record<string, unknown>): string {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-vault-"));
	const file = path.join(dir, "cli");
	fs.writeFileSync(
		file,
		`#!/usr/bin/env node
const outputs = ${JSON.stringify(outputs)};
const key = process.argv.slice(2).join(" ");
if (!(key in outputs)) {
	process.stdout.write("leaked-stdout-password");
	process.stderr.write("[ERROR] account is not signed in\\nsecond line\\n");
	process.exit(1);
}
const out = outputs[key];
process.stdout.write(typeof out === "string" ? out : JSON.stringify(out));
`,
	);
	fs.chmodSync(file, 0o755);
	return file;
}

describe("loginMatches", () => {
	it.each([
		["example.com", "https://example.com/login", true],
		["example.com", "https://accounts.example.com/login", true],
		["https://accounts.example.com", "https://example.com/", false],
		["example.com", "https://example.com.evil.example/", false],
		["example.com", "https://notexample.com/", false],
		["example.com", "http://example.com/", false],
		["http://example.com", "http://example.com/", true],
		["http://example.com", "https://example.com/", true],
		["https://example.com:8443", "https://example.com/", false],
		["https://example.com:8443", "https://example.com:8443/", true],
		["android://com.example.app", "https://example.com/", false],
		["", "https://example.com/", false],
	])("%s on %s: %s", (saved, url, matches) => {
		expect(loginMatches(saved, url)).toBe(matches);
	});
});

describe("1Password", () => {
	const op = program({
		"item list --categories Login --format json": [
			{
				id: "abc",
				title: "Example",
				additional_information: "ada@example.com",
				urls: [
					{ label: "website", primary: true, href: "https://example.com" },
				],
			},
			{ id: "nourl", title: "Note-like login" },
		],
		"item get abc --reveal --format json": {
			id: "abc",
			fields: [
				{
					id: "username",
					type: "STRING",
					purpose: "USERNAME",
					value: "ada@example.com",
				},
				{
					id: "password",
					type: "CONCEALED",
					purpose: "PASSWORD",
					value: "op-password",
				},
				{ id: "notes", type: "STRING", purpose: "NOTES", value: "" },
				{
					id: "otp",
					type: "OTP",
					value: "otpauth://totp/x?secret=JBSWY3DP",
					totp: "123456",
				},
			],
		},
	});

	it("lists logins by username and site, and reveals one with its current code", async () => {
		const vault = onePassword(op);
		expect(await vault.logins()).toEqual([
			{ id: "abc", username: "ada@example.com", urls: ["https://example.com"] },
			{ id: "nourl", username: "", urls: [] },
		]);
		expect(await vault.credentials("abc")).toEqual({
			username: "ada@example.com",
			password: "op-password",
			otp: "123456",
		});
	});

	it("says how to unlock it, and never repeats what it printed", async () => {
		const failed = onePassword(op).credentials("locked");
		await expect(failed).rejects.toThrow(
			"1Password refused: [ERROR] account is not signed in. Unlock the 1Password app",
		);
		await expect(failed).rejects.not.toThrow(/leaked-stdout-password/);
		await expect(onePassword("/no/such/op").logins()).rejects.toThrow(
			"1Password's command-line tool, /no/such/op, is not installed.",
		);
	});
});

describe("Bitwarden", () => {
	const bw = program({
		"list items": [
			{
				id: "b1",
				type: 1,
				login: {
					username: "bob@example.com",
					password: "bw-password",
					totp: "JBSWY3DPEHPK3PXP",
					uris: [{ match: null, uri: "https://example.com" }],
				},
			},
			{ id: "card", type: 3, card: {} },
		],
		"get item b1": {
			id: "b1",
			type: 1,
			login: {
				username: "bob@example.com",
				password: "bw-password",
				totp: "JBSWY3DPEHPK3PXP",
				uris: [{ uri: "https://example.com" }],
			},
		},
		"get totp b1": "654321\n",
	});

	it("lists logins only, and reveals one with its current code", async () => {
		const vault = bitwarden(bw);
		expect(await vault.logins()).toEqual([
			{ id: "b1", username: "bob@example.com", urls: ["https://example.com"] },
		]);
		expect(await vault.credentials("b1")).toEqual({
			username: "bob@example.com",
			password: "bw-password",
			otp: "654321",
		});
	});
});

describe("a program of the person's own", () => {
	it("lists and reveals through `list` and `get <id>`", async () => {
		const vault = execVault(
			program({
				list: [{ id: 7, username: "cy@example.com", urls: ["example.com"] }],
				"get 7": { username: "cy@example.com", password: "exec-password" },
			}),
		);
		expect(await vault.logins()).toEqual([
			{ id: "7", username: "cy@example.com", urls: ["example.com"] },
		]);
		expect(await vault.credentials("7")).toEqual({
			username: "cy@example.com",
			password: "exec-password",
			otp: undefined,
		});
	});

	it("refuses output that is not JSON without repeating it", async () => {
		const vault = execVault(program({ list: "secret-ish text" }));
		await expect(vault.logins()).rejects.toThrow(
			/printed something that is not JSON\.$/,
		);
	});
});

describe("vaultFor", () => {
	it("names the managers it knows", () => {
		expect(vaultFor("1password").title).toBe("1Password");
		expect(vaultFor("bitwarden").title).toBe("Bitwarden");
		expect(vaultFor("exec:/usr/local/bin/my-vault").title).toBe(
			"/usr/local/bin/my-vault",
		);
		expect(() => vaultFor("keychain")).toThrow(
			"--password-manager keychain is not one of 1password, bitwarden or exec:<program>.",
		);
	});
});
