// The launchers in this package: every part of python/ whose src/ carries a
// repos.yml (the rule CI, the release and scripts/ use too). Each has its
// TypeScript twin in <launcher>/src/; a launcher without one fails here rather
// than shipping half a launcher.
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export const PYTHON = path.resolve(ROOT, "..", "python");

export const LAUNCHERS = fs
	.readdirSync(PYTHON, { withFileTypes: true })
	.filter(
		(entry) =>
			entry.isDirectory() &&
			fs.existsSync(path.join(PYTHON, entry.name, "src", "repos.yml")),
	)
	.map((entry) => entry.name)
	.sort();

if (LAUNCHERS.length === 0)
	throw new Error(`no launcher (a part with src/repos.yml) in ${PYTHON}`);
for (const launcher of LAUNCHERS) {
	if (!fs.existsSync(path.join(ROOT, launcher, "src", "index.ts")))
		throw new Error(
			`python/${launcher}/src has no TypeScript twin at typescript/${launcher}/src/index.ts`,
		);
}
