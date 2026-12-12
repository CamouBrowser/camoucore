/**
 * A launcher's command, the bin of the browser repository's `<launcher>`
 * package (RELEASING.md, "The wrapper packages"): `<launcher> mcp ...` serves
 * the browser over MCP; everything else is the launcher's CLI (__main__.ts).
 * The launcher's cli.ts checks the Node.js floor first, then calls this.
 */
let invoked: string | undefined;

/** The name the running command was typed as (runBin), if it was run as one. */
export function invokedAs(): string | undefined {
	return invoked;
}

export async function runBin(
	/** The launcher's name, as its command is typed. */
	name: string,
	/** The URL of the launcher's index.js, which the MCP server imports. */
	launcher: string,
	/** Imports the launcher's __main__.ts, which runs its CLI. */
	main: () => Promise<unknown>,
): Promise<void> {
	invoked = name;
	if (process.argv[2] === "mcp") {
		// Imported only here, and before the launcher: the server takes stdout for
		// the protocol before anything the launcher loads can print to it.
		const { serve } = await import("../mcp/cli.js");
		await serve(process.argv.slice(3), { launcher, program: `${name} mcp` });
	} else {
		await main();
	}
}
