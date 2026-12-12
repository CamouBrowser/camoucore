/**
 * camoucore/camoucat, Camoufox under the name it is moving to, is this
 * launcher: package.json exports it from the launcher's own files, so Node
 * loads one copy whichever name imports it. Twin of
 * python/camoufox/tests/test_aliases.py; scripts/check-pack.mjs checks the
 * same through an installed wrapper. Needs `pnpm build`.
 */
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";
import { PRODUCT } from "../src/product.js";

const require = createRequire(import.meta.url);

it("camoucat is an alias", () => {
	expect(PRODUCT.aliases).toContain("camoucat");
});

describe.each(PRODUCT.aliases)("camoucore/%s", (alias) => {
	it("is the launcher's entry point and modules", () => {
		expect(require.resolve(`camoucore/${alias}`)).toBe(
			require.resolve("camoucore/camoufox"),
		);
		for (const module of ["browser-pin.js", "sync_api.js", "__main__.js"]) {
			expect(require.resolve(`camoucore/${alias}/${module}`)).toBe(
				require.resolve(`camoucore/camoufox/${module}`),
			);
		}
	});

	it("has a command of its own, named after the alias", () => {
		const cli = require.resolve(`camoucore/${alias}/cli.js`);
		expect(cli).toMatch(new RegExp(`/dist/${alias}/src/cli\\.js$`));
		const help = spawnSync(process.execPath, [cli, "--help"], {
			encoding: "utf8",
		});
		expect(help.status, help.stderr).toBe(0);
		expect(help.stdout).toContain("fetch");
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
