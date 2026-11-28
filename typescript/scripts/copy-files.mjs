// Copy the data files from the Python package, which holds the one copy of
// each, into dist/ beside the modules that read them: the core's DATA_FILES
// (core/src/data.ts) from python/core/src/ into dist/core/src/data-files/, and
// each launcher's (<launcher>/src/paths.ts) from python/<launcher>/src/ into
// dist/<launcher>/src/data-files/. Runs after tsc, so the lists come from the
// compiled modules.
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { LAUNCHERS, PYTHON } from "./launchers.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function copy(module, from, to) {
	const { DATA_FILES } = await import(path.join(ROOT, "dist", module));
	fs.rmSync(to, { recursive: true, force: true });
	for (const name of DATA_FILES) {
		fs.mkdirSync(path.dirname(path.join(to, name)), { recursive: true });
		fs.copyFileSync(path.join(from, name), path.join(to, name));
	}
	console.log(
		`copied ${DATA_FILES.length} data files from ${path.relative(ROOT, from)} -> ${path.relative(ROOT, to)}`,
	);
}

for (const [part, module] of [
	["core", "data.js"],
	...LAUNCHERS.map((launcher) => [launcher, "paths.js"]),
]) {
	await copy(
		path.join(part, "src", module),
		path.join(PYTHON, part, "src"),
		path.join(ROOT, "dist", part, "src", "data-files"),
	);
}
