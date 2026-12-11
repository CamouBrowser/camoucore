/**
 * A launcher's data files and its fpgen model directory, for its paths.ts:
 * that module is a leaf of the launcher's module graph (pkgman.ts and
 * multiversion.ts import each other, and both need these values while they
 * are still being evaluated), so it binds them with the functions here.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { setModelDir } from "fpgen-js";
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
 * Keep the launcher's fpgen model in its cache, beside the browsers, unless
 * <NAME>_FPGEN_DATA names another directory.
 */
export function useFpgenModelDir(product: Product): void {
	setModelDir(
		product.getenv("FPGEN_DATA") || path.join(product.cacheDir, "fpgen"),
	);
}
