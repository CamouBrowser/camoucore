/**
 * Camoucat was Camoufox. camoucore/camoufox is this launcher under its old
 * name: package.json exports camoucore/camoufox/*.js from camoucat's own
 * files, so Node loads one copy whichever name imports it, and its entry
 * point and command warn once that the launcher is now Camoucat. Twin of
 * python/camoucat/tests/test_aliases.py; scripts/check-pack.mjs checks the
 * same through installed wrappers. Needs `pnpm build`.
 */
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";
import { PRODUCT } from "../src/product.js";

const require = createRequire(import.meta.url);
const WARNING = "DeprecationWarning: Camoufox is now Camoucat.";

it("camoufox is Camoucat's old name", () => {
	expect(PRODUCT.name).toBe("camoucat");
	expect(PRODUCT.aliases).toEqual(["camoufox"]);
});

describe.each(PRODUCT.aliases)("camoucore/%s", (alias) => {
	it("is the launcher's modules", () => {
		for (const module of ["browser-pin.js", "sync_api.js", "__main__.js"]) {
			expect(require.resolve(`camoucore/${alias}/${module}`)).toBe(
				require.resolve(`camoucore/camoucat/${module}`),
			);
		}
	});

	it("exports what the launcher does, and warns once", () => {
		const probe = spawnSync(
			process.execPath,
			[
				"--input-type=module",
				"-e",
				`const alias = await import("camoucore/${alias}");
				const real = await import("camoucore/camoucat");
				await import("camoucore/${alias}");
				const same = Object.keys(alias).join() === Object.keys(real).join() &&
					Object.keys(real).every((k) => alias[k] === real[k]);
				console.log(same, typeof alias.Camoufox, alias.Camoufox === real.Camoucat);`,
			],
			{ cwd: import.meta.dirname, encoding: "utf8" },
		);
		expect(probe.status, probe.stderr).toBe(0);
		expect(probe.stdout.trim()).toBe("true function true");
		expect(probe.stderr.split(WARNING).length - 1).toBe(1);
	});

	it("has a command of its own, named after the old name, that warns once", () => {
		const cli = require.resolve(`camoucore/${alias}/cli.js`);
		expect(cli).toMatch(new RegExp(`/dist/${alias}/src/cli\\.js$`));
		const help = spawnSync(process.execPath, [cli, "--help"], {
			encoding: "utf8",
		});
		expect(help.status, help.stderr).toBe(0);
		expect(help.stdout).toContain("fetch");
		expect(help.stderr.split(WARNING).length - 1).toBe(1);
		// Its usage names the command as it was run.
		expect(help.stdout).toContain(`Usage: ${alias} `);
		// A stray positional: the MCP server refuses with its usage, naming
		// the command, before it loads anything.
		const mcp = spawnSync(process.execPath, [cli, "mcp", "extra"], {
			encoding: "utf8",
		});
		expect(mcp.status).toBe(2);
		expect(mcp.stderr).toContain(`usage: ${alias} mcp`);
	});
});

it("the launcher's own command does not warn", () => {
	const help = spawnSync(
		process.execPath,
		[require.resolve("camoucore/camoucat/cli.js"), "--help"],
		{ encoding: "utf8" },
	);
	expect(help.status, help.stderr).toBe(0);
	expect(help.stdout).toContain("Usage: camoucat ");
	expect(help.stderr).not.toContain("is now");
});
