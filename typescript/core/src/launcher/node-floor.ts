/**
 * The Node.js floor (package.json `engines.node`), checked when a launcher's
 * package loads. CI runs the TypeScript suites on it and on a newer release:
 * what it lacks has a fallback (pycompat.ts parsePyJson, and camoucat's
 * pro-node-compat.ts).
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
