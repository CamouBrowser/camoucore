/**
 * The Node.js floor (package.json `engines.node`), checked when a launcher's
 * package loads. The BrowserForge data package is plain JSON and does not
 * require a decompression-specific Node API. This floor remains shared by
 * the launchers' current package policy.
 * Node-only: the Python launchers have no twin of it.
 */
export const NODE_FLOOR = "20";

/** Throws, naming the floor and this runtime, when the runtime is too old. */
export function assertNodeFloor(
	name: string,
	_z: { zstdDecompressSync?: unknown } = {},
	version: string = process.versions.node,
): void {
	const [major, minor] = version.split(".").map(Number);
	const [floorMajor, floorMinor] = NODE_FLOOR.split(".").map(Number);
	if (major < floorMajor || (major === floorMajor && minor < floorMinor)) {
		throw new Error(
			`${name} needs Node.js >= ${NODE_FLOOR}; this is Node.js ${version}.`,
		);
	}
}
