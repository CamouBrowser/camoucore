/** The package states its Node.js floor (core/tests/launcher-node-floor.test.ts) under its own name. */
import { describe, expect, it } from "vitest";
import { assertNodeFloor, NODE_FLOOR } from "../src/node-floor.js";

describe("Node.js floor", () => {
	it("names camouwolf, the floor and the runtime when node:zlib has no zstd", () => {
		expect(() => assertNodeFloor({}, "20.20.2")).toThrow(
			`camouwolf needs Node.js >= ${NODE_FLOOR} (node:zlib zstd, which the fpgen model archive needs); this is Node.js 20.20.2.`,
		);
	});

	it("passes on this runtime", () => {
		expect(() => assertNodeFloor()).not.toThrow();
	});
});
