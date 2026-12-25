/** Node.js's own zstd and SQLite and the WebAssembly ones Node 20 uses read each other's data. */
import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterAll, describe, expect, it } from "vitest";
import * as compat from "../src/pro-node-compat.js";

const SCRATCH = fs.mkdtempSync(path.join(os.tmpdir(), "pro-node-compat-"));
afterAll(() => fs.rmSync(SCRATCH, { recursive: true }));

const PLAINTEXTS: [string, Buffer][] = [
	["nothing", Buffer.alloc(0)],
	["a few bytes", Buffer.from("hello")],
	["300 bytes", Buffer.alloc(300, "ab")],
	["a chunk's most, compressible", Buffer.alloc(4194304, "hello world ")],
	["a megabyte, incompressible", randomBytes(1 << 20)],
];

const wasm = await compat.wasmZstd();
const native = compat.nodeZstd();

describe.each(PLAINTEXTS)("zstd of %s", (_name, plaintext) => {
	it("comes back, and its frame states its size", () => {
		const frame = wasm.compress(plaintext);
		expect(compat.frameContentSize(frame)).toBe(plaintext.length);
		expect(wasm.decompress(frame, plaintext.length).equals(plaintext)).toBe(
			true,
		);
	});

	it.runIf(native)("crosses between Node's and WebAssembly's", () => {
		const own = native as compat.Zstd;
		const size = plaintext.length;
		expect(
			own.decompress(wasm.compress(plaintext), size).equals(plaintext),
		).toBe(true);
		expect(
			wasm.decompress(own.compress(plaintext), size).equals(plaintext),
		).toBe(true);
	});
});

describe.each([
	["WebAssembly", wasm],
	...(native ? [["Node", native] as const] : []),
] as const)("%s zstd", (_name, zstd) => {
	it("refuses a damaged frame, and one larger than allowed", () => {
		const frame = zstd.compress(Buffer.alloc(5000, "x"));
		expect(() => zstd.decompress(Buffer.from("not a frame"))).toThrow();
		// Node's returns what it read of a cut frame; openChunk checks the size.
		let cut = 0;
		try {
			cut = zstd.decompress(frame.subarray(0, 10)).length;
		} catch {}
		expect(cut).toBeLessThan(5000);
		expect(() => zstd.decompress(frame, 4999)).toThrow();
	});
});

describe.each([
	["openWasmSqlite", compat.openWasmSqlite],
	["openSqlite", compat.openSqlite],
])("%s", (name, open) => {
	it("folds the WAL a killed browser leaves, losing no row", async () => {
		const live = path.join(SCRATCH, `${name}-live.sqlite`);
		const file = path.join(SCRATCH, `${name}.sqlite`);
		fs.writeFileSync(live, "");
		const writer = await compat.openSqlite(live);
		writer.all("PRAGMA journal_mode=WAL");
		writer.all("PRAGMA wal_autocheckpoint=0");
		writer.all("CREATE TABLE t (a)");
		writer.all(
			"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<2000) INSERT INTO t SELECT i FROM n",
		);
		for (const end of ["", "-wal"]) fs.copyFileSync(live + end, file + end);
		writer.close();
		expect(fs.statSync(`${file}-wal`).size).toBeGreaterThan(0);

		const db = await open(file);
		expect(db.all("PRAGMA wal_checkpoint(TRUNCATE)")[0].busy).toBe(0);
		expect(db.all("PRAGMA quick_check")).toEqual([{ quick_check: "ok" }]);
		db.close();
		fs.rmSync(`${file}-wal`, { force: true });
		expect(fs.existsSync(`${file}.lock`)).toBe(false);

		const reader = await compat.openSqlite(file);
		expect(reader.all("SELECT count(*) n FROM t")).toEqual([{ n: 2000 }]);
		reader.close();
	});

	it("throws on a file that is no database", async () => {
		const file = path.join(SCRATCH, `${name}-bad.sqlite`);
		fs.writeFileSync(file, randomBytes(4096));
		await expect(
			(async () => {
				const db = await open(file);
				try {
					db.all("PRAGMA quick_check");
				} finally {
					db.close();
				}
			})(),
		).rejects.toThrow();
	});
});
