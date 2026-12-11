/**
 * The shared launcher code's page scripts and messages are the Python
 * package's, byte for byte (python/core/src/launcher/).
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";
import { DATA_FILES } from "../src/data.js";
import {
	FRAME_ORIGIN,
	VIEWPORT,
} from "../src/launcher/_humanize_playwright.js";
import { FILL_NEEDS_CLICK } from "../src/launcher/driver_defaults.js";

const PYTHON = path.resolve(
	path.dirname(fileURLToPath(import.meta.url)),
	"../../../python/core/src/launcher",
);

it("has driver_defaults.py's FILL_NEEDS_CLICK", () => {
	const source = fs.readFileSync(
		path.join(PYTHON, "driver_defaults.py"),
		"utf-8",
	);
	expect(source.match(/^FILL_NEEDS_CLICK = """([\s\S]*?)"""$/m)?.[1]).toBe(
		FILL_NEEDS_CLICK,
	);
});

it.each([
	["_VIEWPORT", VIEWPORT],
	["_FRAME_ORIGIN", FRAME_ORIGIN],
])("has _humanize_playwright.py's %s", (name, script) => {
	const source = fs.readFileSync(
		path.join(PYTHON, "_humanize_playwright.py"),
		"utf-8",
	);
	expect(source.match(new RegExp(`^${name} = '([^'\n]*)'$`, "m"))?.[1]).toBe(
		script,
	);
});

it("ships the shared messages", () => {
	expect(DATA_FILES).toContain("launcher/warnings.yml");
	expect(fs.existsSync(path.join(PYTHON, "warnings.yml"))).toBe(true);
});
