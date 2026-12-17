/**
 * A launcher's data files and its BrowserForge data directory, for its paths.ts:
 * that module is a leaf of the launcher's module graph (pkgman.ts and
 * multiversion.ts import each other, and both need these values while they
 * are still being evaluated), so it binds them with the functions here.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { parse as parseYaml } from "yaml";
import type { Product } from "../product.js";

/** Reads a data file (relative to `dir`), parsed as YAML or JSON by its extension. */
export function dataFileLoader(dir: string): <T = any>(file: string) => T {
	return <T = any>(file: string): T => {
		const text = fs.readFileSync(path.resolve(dir, file), "utf-8");
		return (file.endsWith(".yml") ? parseYaml(text) : JSON.parse(text)) as T;
	};
}

/**
 * Configure BrowserForge's data directory from the launcher's environment.
 * Not from <LAUNCHER>_FPGEN_DATA: an fpgen model is not a BrowserForge one.
 * BrowserForge reads one model per process, so BROWSERFORGE_DATA, when set,
 * outranks a launcher's own override.
 */
export function useBrowserForgeDataDir(product: Product): void {
	const directory =
		process.env.BROWSERFORGE_DATA || product.getenv("BROWSERFORGE_DATA");
	if (directory) process.env.BROWSERFORGE_DATA = directory;
}
