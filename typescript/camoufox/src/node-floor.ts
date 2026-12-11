/**
 * The Node.js floor, checked when this package loads: this launcher's binding
 * of core/src/launcher/node-floor.ts, which says why it is checked.
 */
import * as core from "../../core/src/launcher/node-floor.js";
import { PRODUCT } from "./product.js";

export const NODE_FLOOR = core.NODE_FLOOR;

/** Throws, naming the floor and this runtime, when node:zlib has no zstd. */
export function assertNodeFloor(
	z?: { zstdDecompressSync?: unknown },
	version?: string,
): void {
	core.assertNodeFloor(PRODUCT.name, z, version);
}

assertNodeFloor();
