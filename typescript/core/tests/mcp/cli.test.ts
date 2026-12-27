/** The built server as a client runs it: spawned, speaking MCP on stdio. */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { afterEach, describe, expect, it } from "vitest";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CLI = path.join(
	HERE,
	"..",
	"..",
	"..",
	"dist",
	"core",
	"src",
	"mcp",
	"main.js",
);

let client: Client | undefined;
afterEach(async () => {
	await client?.close();
});

describe("camoucore-mcp", () => {
	it("keeps the launcher's output off the protocol and launches its engine", async () => {
		const log = path.join(
			fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-")),
			"calls.log",
		);
		client = new Client({ name: "test", version: "1.0.0" });
		const protocolErrors: Error[] = [];
		client.onerror = (error) => protocolErrors.push(error);
		await client.connect(
			new StdioClientTransport({
				command: process.execPath,
				args: [CLI, path.join(HERE, "fake-launcher.mjs")],
				env: { PATH: process.env.PATH ?? "", FAKE_LAUNCHER_LOG: log },
				stderr: "ignore",
			}),
		);
		const opened: any = await client.callTool({
			name: "session_open",
			arguments: {},
		});
		expect(opened.isError).toBeFalsy();
		expect(protocolErrors).toEqual([]);
		// The browser type comes from the Playwright the launcher resolves.
		const launch = JSON.parse(fs.readFileSync(log, "utf8").split("\n")[0]);
		expect(launch.engine).toBe("firefox");
	});

	it("serves each session as a page to watch it on with --live-view", async () => {
		client = new Client({ name: "test", version: "1.0.0" });
		await client.connect(
			new StdioClientTransport({
				command: process.execPath,
				args: [CLI, path.join(HERE, "fake-launcher.mjs"), "--live-view"],
				env: { PATH: process.env.PATH ?? "" },
				stderr: "ignore",
			}),
		);
		const opened: any = await client.callTool({
			name: "session_open",
			arguments: {},
		});
		const { live_view } = JSON.parse(opened.content[0].text);
		expect((await fetch(live_view)).status).toBe(200);
	});

	it("refuses a package that is not a launcher, a missing profile, and no package at all", () => {
		const notLauncher = spawnSync(process.execPath, [CLI, "zod"], {
			encoding: "utf8",
		});
		expect(notLauncher.status).not.toBe(0);
		expect(notLauncher.stderr).toContain(
			"zod does not export PRODUCT and NewBrowser",
		);

		const noProfile = spawnSync(
			process.execPath,
			[CLI, "zod", "--profile", path.join(HERE, "no-such-profile")],
			{ encoding: "utf8" },
		);
		expect(noProfile.status).toBe(2);
		expect(noProfile.stderr).toContain("no-such-profile is not a directory");

		const noUploads = spawnSync(
			process.execPath,
			[CLI, "zod", "--uploads", path.join(HERE, "no-such-uploads")],
			{ encoding: "utf8" },
		);
		expect(noUploads.status).toBe(2);
		expect(noUploads.stderr).toContain("no-such-uploads is not a directory");

		const secretsFile = path.join(
			fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-mcp-")),
			"secrets.json",
		);
		fs.writeFileSync(
			secretsFile,
			JSON.stringify({ "example.com": { username: "dev", password: "abcd" } }),
		);
		fs.chmodSync(secretsFile, 0o600);
		const shortSecret = spawnSync(
			process.execPath,
			[CLI, "zod", "--secrets", secretsFile],
			{ encoding: "utf8" },
		);
		expect(shortSecret.stderr).toContain(
			"Secret example.com username is under 4 characters",
		);
		expect(shortSecret.stderr).not.toContain("password is under");

		const none = spawnSync(process.execPath, [CLI], { encoding: "utf8" });
		expect(none.status).toBe(2);
		expect(none.stderr).toContain("usage: camoucore-mcp <launcher>");
	});
});

describe("<launcher> mcp, the launcher bin", () => {
	const bin = (launcher: string) =>
		path.join(HERE, "..", "..", "..", "dist", launcher, "src", "cli.js");

	for (const launcher of ["camoufox", "camouwolf"]) {
		it(`${launcher} mcp serves that launcher; anything else is its CLI`, () => {
			// The launcher is fixed, so a positional is one too many, and the
			// usage names the command the user typed.
			const extra = spawnSync(process.execPath, [bin(launcher), "mcp", "zod"], {
				encoding: "utf8",
			});
			expect(extra.status).toBe(2);
			expect(extra.stderr).toContain(
				`usage: ${launcher} mcp [--secrets <file>]`,
			);
			expect(extra.stderr).not.toContain("<launcher>");

			const badFlag = spawnSync(
				process.execPath,
				[bin(launcher), "mcp", "--no-such-flag"],
				{ encoding: "utf8" },
			);
			expect(badFlag.status).toBe(2);
			expect(badFlag.stderr).toContain(`usage: ${launcher} mcp`);

			const help = spawnSync(process.execPath, [bin(launcher), "--help"], {
				encoding: "utf8",
			});
			expect(help.status).toBe(0);
			expect(help.stdout).toContain("fetch");
		});

		it(`${launcher} mcp speaks MCP on a clean stdout`, async () => {
			client = new Client({ name: "test", version: "1.0.0" });
			const protocolErrors: Error[] = [];
			client.onerror = (error) => protocolErrors.push(error);
			await client.connect(
				new StdioClientTransport({
					command: process.execPath,
					args: [bin(launcher), "mcp"],
					env: { PATH: process.env.PATH ?? "" },
					stderr: "ignore",
				}),
			);
			const { tools } = await client.listTools();
			expect(tools.map((tool) => tool.name)).toContain("session_open");
			expect(protocolErrors).toEqual([]);
		});
	}
});
