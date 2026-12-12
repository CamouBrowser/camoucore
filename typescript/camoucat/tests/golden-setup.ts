/**
 * vitest globalSetup: record the golden fixtures from pythonlib before any test
 * reads them.
 *
 * The goldens are pythonlib's own output over fixed inputs
 * (camoucat/scripts/golden/*.py -> camoucat/tests/fixtures/{launch,identity}). They are
 * regenerated on every run rather than committed, so the TS tests always
 * compare against the pythonlib in this checkout: a pythonlib change that
 * typescript/ does not mirror fails here.
 */
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const REPO = path.resolve(
	path.dirname(fileURLToPath(import.meta.url)),
	"..",
	"..",
	"..",
);

/** The interpreter with pythonlib installed: $CAMOUCAT_PYTHON, else the repo's .venv. */
export const PYTHON =
	process.env.CAMOUCAT_PYTHON ??
	path.join(
		REPO,
		".venv",
		process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
	);

const GENERATORS: string[][] = [["launch_golden.py"], ["identity_golden.py"]];

export default function setup(): void {
	if (!fs.existsSync(PYTHON)) {
		throw new Error(
			`The golden fixtures are recorded from pythonlib, and ${PYTHON} does not exist. ` +
				"From the repo root:\n" +
				"  python3.14 -m venv .venv\n" +
				"  .venv/bin/pip install -r python/requirements-dev.txt -e python\n" +
				"  .venv/bin/python python/core/scripts/pin-fpgen-model.py\n" +
				"or point CAMOUCAT_PYTHON at an interpreter that has them.",
		);
	}
	// The fixtures must come from this checkout's pythonlib: an interpreter
	// with another camoucore installed would record that one's output.
	const where = spawnSync(
		PYTHON,
		[
			"-c",
			"import camoucore, pathlib; print(pathlib.Path(camoucore.__file__).parent)",
		],
		{ cwd: REPO, encoding: "utf-8" },
	);
	const expected = path.join(REPO, "python", "core", "src");
	if (where.status !== 0 || path.resolve(where.stdout.trim()) !== expected) {
		throw new Error(
			`${PYTHON} imports camoucore from ${where.stdout.trim() || "nowhere"}, not ${expected}. ` +
				"Install this checkout into it: pip install -e python",
		);
	}
	for (const [script, ...args] of GENERATORS) {
		const proc = spawnSync(
			PYTHON,
			[
				path.join(REPO, "typescript", "camoucat", "scripts", "golden", script),
				...args,
			],
			{
				cwd: REPO,
				encoding: "utf-8",
				stdio: ["ignore", "pipe", "pipe"],
				env: process.env,
			},
		);
		if (proc.status !== 0) {
			throw new Error(
				`${script} exited ${proc.status ?? proc.signal}:\n${proc.stderr}`,
			);
		}
	}
}
