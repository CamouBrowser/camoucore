/**
 * What a Pro profile's state needs of Node.js that the package's floor (20)
 * lacks: zstd (node:zlib, 22.15) and SQLite (node:sqlite, 22.13 without a
 * flag). Node's own is used where it exists; elsewhere a WebAssembly build,
 * loaded only then. The Python launcher has no twin of it.
 */
import * as fs from "node:fs";
import * as zlib from "node:zlib";

// ── zstd ────────────────────────────────────────────────────────────────────

export const ZSTD_LEVEL = 3;

export interface Zstd {
	compress(data: Uint8Array): Buffer;
	/** Throws when the frame is damaged, or says it holds more than `maxSize` bytes. */
	decompress(frame: Uint8Array, maxSize?: number): Buffer;
}

/** node:zlib's zstd, or null where this Node.js has none. */
export function nodeZstd(): Zstd | null {
	if (typeof zlib.zstdCompressSync !== "function") return null;
	return {
		compress: (data) =>
			zlib.zstdCompressSync(data, {
				params: { [zlib.constants.ZSTD_c_compressionLevel]: ZSTD_LEVEL },
			}),
		decompress: (frame, maxSize) =>
			zlib.zstdDecompressSync(
				frame,
				maxSize === undefined ? {} : { maxOutputLength: Math.max(maxSize, 1) },
			),
	};
}

/** The decompressed size a zstd frame's header states (RFC 8878, 3.1.1.1), or null. */
export function frameContentSize(frame: Uint8Array): number | null {
	const bytes = Buffer.from(frame.buffer, frame.byteOffset, frame.byteLength);
	if (bytes.length < 5 || bytes.readUInt32LE(0) !== 0xfd2fb528) return null;
	const descriptor = bytes[4];
	const singleSegment = (descriptor >> 5) & 1;
	const width = [singleSegment, 2, 4, 8][descriptor >> 6];
	const at = 5 + (singleSegment ? 0 : 1) + [0, 1, 2, 4][descriptor & 3];
	if (width === 0 || bytes.length < at + width) return null;
	if (width === 1) return bytes[at];
	if (width === 2) return bytes.readUInt16LE(at) + 256;
	if (width === 4) return bytes.readUInt32LE(at);
	return Number(bytes.readBigUInt64LE(at));
}

export async function wasmZstd(): Promise<Zstd> {
	const { Zstd: Wasm } = await import("@hpcc-js/wasm-zstd");
	const zstd = await Wasm.load();
	return {
		compress: (data) => Buffer.from(zstd.compress(data, ZSTD_LEVEL)),
		decompress: (frame, maxSize) => {
			// Checked before it is written out: this build takes no output limit.
			const size = frameContentSize(frame);
			if (maxSize !== undefined && size !== null && size > maxSize) {
				throw new RangeError(
					`the frame holds ${size} bytes, more than ${maxSize}`,
				);
			}
			return Buffer.from(zstd.decompress(frame));
		},
	};
}

export async function loadZstd(): Promise<Zstd> {
	return nodeZstd() ?? (await wasmZstd());
}

// ── SQLite ──────────────────────────────────────────────────────────────────

export interface Sqlite {
	/** The rows of one statement. */
	all(sql: string): Record<string, unknown>[];
	close(): void;
}

export async function openWasmSqlite(file: string): Promise<Sqlite> {
	const { default: sqlite } = await import("node-sqlite3-wasm");
	const db = new sqlite.Database(file, { fileMustExist: true });
	const close = () => {
		db.close();
		// Its lock is a directory beside the file, which must not travel.
		fs.rmSync(`${file}.lock`, { recursive: true, force: true });
	};
	try {
		// WebAssembly has no shared memory for a WAL index; SQLite keeps the
		// index in its own memory when it holds the file exclusively. The lock
		// is not the operating system's, so another process's is not seen: a
		// caller first waits for the browser to let go (profileReleased).
		db.exec("PRAGMA locking_mode=EXCLUSIVE");
	} catch (error) {
		close();
		throw error;
	}
	return { all: (sql) => db.all(sql) as Record<string, unknown>[], close };
}

export async function openSqlite(file: string): Promise<Sqlite> {
	let node: typeof import("node:sqlite");
	try {
		node = await import("node:sqlite");
	} catch {
		return openWasmSqlite(file);
	}
	const db = new node.DatabaseSync(file);
	return {
		all: (sql) => db.prepare(sql).all() as Record<string, unknown>[],
		close: () => db.close(),
	};
}
