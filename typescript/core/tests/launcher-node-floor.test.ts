/** A launcher states its Node.js floor before loading the runtime. */
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { assertNodeFloor, NODE_FLOOR } from "../src/launcher/node-floor.js";

const PACKAGE = JSON.parse(
	fs.readFileSync(
		path.join(
			path.dirname(fileURLToPath(import.meta.url)),
			"..",
			"..",
			"package.json",
		),
		"utf-8",
	),
);

describe("Node.js floor", () => {
	it("is the one package.json declares", () => {
		expect(PACKAGE.engines.node.replace(/[>=\s]/g, "")).toBe(NODE_FLOOR);
	});

	it("names the launcher, the floor and the runtime when node:zlib has no zstd", () => {
		expect(() => assertNodeFloor("camoutestfox", {}, "19.20.2")).toThrow(
			`camoutestfox needs Node.js >= ${NODE_FLOOR}; this is Node.js 19.20.2.`,
		);
	});

	it("passes on this runtime", () => {
		expect(() => assertNodeFloor("camoutestfox")).not.toThrow();
	});
});
