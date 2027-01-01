/**
 * unzip() streams each entry to disk. It used to read the whole archive into
 * memory, over 2 GB for a browser, and small servers ran out.
 */
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import AdmZip from "adm-zip";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { unzip } from "../src/download.js";
import { CorruptedDownload } from "../src/exceptions.js";

let tmp: string;
let out: string;

beforeEach(() => {
	tmp = fs.mkdtempSync(path.join(os.tmpdir(), "camoucore-unzip-"));
	out = path.join(tmp, "out");
	fs.mkdirSync(out);
});

afterEach(() => {
	vi.restoreAllMocks();
	fs.rmSync(tmp, { recursive: true, force: true });
});

function zipOf(files: Record<string, Buffer>): Buffer {
	const zip = new AdmZip();
	for (const [name, data] of Object.entries(files)) zip.addFile(name, data);
	return zip.toBuffer();
}

it.each(["path", "buffer"])("extracts every entry from a %s", async (from) => {
	const big = randomBytes(300_000);
	const archive = zipOf({
		"empty-dir/": Buffer.alloc(0),
		"empty.txt": Buffer.alloc(0),
		"a/b/big.bin": big,
		"a/text.txt": Buffer.from("text".repeat(50_000)),
	});
	const file = path.join(tmp, "a.zip");
	fs.writeFileSync(file, archive);
	fs.writeFileSync(path.join(out, "empty.txt"), "an older file is replaced");

	await unzip(from === "path" ? file : archive, out, undefined, false);

	expect(fs.readdirSync(out).sort()).toEqual(["a", "empty-dir", "empty.txt"]);
	expect(fs.statSync(path.join(out, "empty-dir")).isDirectory()).toBe(true);
	expect(fs.readFileSync(path.join(out, "empty.txt"))).toHaveLength(0);
	expect(fs.readFileSync(path.join(out, "a/b/big.bin")).equals(big)).toBe(true);
	expect(fs.readFileSync(path.join(out, "a/text.txt"), "utf-8")).toBe(
		"text".repeat(50_000),
	);
});

it("rejects an entry whose data does not match its CRC-32", async () => {
	// Random data is stored nearly as is, so a flipped byte still inflates.
	const data = randomBytes(10_000);
	const archive = zipOf({ "a.bin": data });
	const at = archive.indexOf(data.subarray(5_000, 5_016));
	expect(at).toBeGreaterThan(0);
	archive[at] ^= 0xff;
	await expect(unzip(archive, out, undefined, false)).rejects.toThrow(
		CorruptedDownload,
	);
});

it("writes nothing outside the target", async () => {
	const archive = zipOf({ "xx/evil.txt": Buffer.from("x") });
	for (let at = archive.indexOf("xx/"); at >= 0; at = archive.indexOf("xx/")) {
		archive.write("../", at);
	}
	await expect(unzip(archive, out, undefined, false)).rejects.toThrow(
		"invalid relative path",
	);
	expect(fs.existsSync(path.join(tmp, "evil.txt"))).toBe(false);
});

it("reports progress up to completion", async () => {
	const written: string[] = [];
	vi.spyOn(process.stdout, "write").mockImplementation((chunk) => {
		written.push(String(chunk));
		return true;
	});
	const archive = zipOf({ a: Buffer.from("1"), b: Buffer.from("2") });
	await unzip(archive, out, "Extracting x", false);
	expect(written).toEqual([
		"\rExtracting x: 50%",
		"\rExtracting x: 100%",
		"\rExtracting x: Complete\n",
	]);
});

it("holds neither the archive nor an entry in memory", () => {
	const size = 512 * 1024 * 1024;
	const file = path.join(tmp, "big.zip");
	// Both in processes of their own. On Linux a child's maxRSS starts at its
	// parent's, so building the archive here would hide what unzip() uses.
	const node = (script: string) => {
		const run = spawnSync(
			process.execPath,
			["--input-type=module", "-e", script, file, out],
			{ cwd: import.meta.dirname, encoding: "utf-8" },
		);
		expect(run.stderr).toBe("");
		return run.stdout;
	};
	node(`
		import AdmZip from "adm-zip";
		const zip = new AdmZip();
		zip.addFile("big.bin", Buffer.alloc(${size}));
		zip.getEntry("big.bin").header.method = 0; // stored, not compressed
		zip.writeZip(process.argv[1]);
	`);
	expect(fs.statSync(file).size).toBeGreaterThan(size);

	const grown = node(`
		import { unzip } from "../../dist/core/src/download.js";
		const before = process.resourceUsage().maxRSS;
		await unzip(process.argv[1], process.argv[2], undefined, false);
		console.log(process.resourceUsage().maxRSS - before);
	`);
	expect(fs.statSync(path.join(out, "big.bin")).size).toBe(size);
	expect(Number(grown) * 1024).toBeLessThan(size / 2); // maxRSS is in KiB
});
