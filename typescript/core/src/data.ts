/**
 * The data files camoucore ships. They live in python/core/src/, the one
 * copy in the repository; `pnpm build` copies them into data-files/ beside
 * this module in dist/.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { parse as parseYaml } from "yaml";

export const DATA_FILES: readonly string[] = [
	"antibot-rules.json",
	"fpgen-model.json",
	"geoip.yml",
	"territoryInfo.xml",
	"timezones.json",
	"launcher/warnings.yml",
	"warnings.yml",
];

/**
 * Where a part's data files are read from: data-files/ beside the module in a
 * built package, else python/<part>/src/, the one copy in the repository, found
 * upward from the module (src/ in the repository, dist/ before the build has
 * copied them).
 */
export function localData(moduleDir: string, part: string): string {
	const copied = path.join(moduleDir, "data-files");
	if (fs.existsSync(copied)) return copied;
	for (let dir = moduleDir; ; dir = path.dirname(dir)) {
		const sources = path.join(dir, "python", part, "src");
		if (fs.existsSync(sources)) return sources;
		if (path.dirname(dir) === dir) return copied;
	}
}

/** data-files/ beside this module in a built package, else python/core/src/ itself. */
export const LOCAL_DATA: string = localData(import.meta.dirname, "core");

/** A data file, parsed as YAML or JSON by its extension. */
export function loadDataFile<T = any>(file: string): T {
	const text = fs.readFileSync(path.join(LOCAL_DATA, file), "utf-8");
	return (file.endsWith(".yml") ? parseYaml(text) : JSON.parse(text)) as T;
}
