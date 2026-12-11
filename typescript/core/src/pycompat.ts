/**
 * CPython behaviours the launchers reproduce exactly, so the same inputs give
 * the same result in Python and TypeScript. A launcher's pycompat.ts holds the
 * rest (its identity layer's orjson bytes, str(), crc32, float sums).
 */

/** Compare two strings by code point, as Python (and UTF-8 bytes) order them. */
export function comparePyStr(a: string, b: string): number {
	if (a === b) return 0;
	const n = Math.min(a.length, b.length);
	for (let i = 0; i < n; i++) {
		const ca = a.charCodeAt(i);
		const cb = b.charCodeAt(i);
		if (ca === cb) continue;
		// Surrogates (0xD800-0xDFFF) encode code points above every other
		// BMP unit, so only the surrogate-vs-high-BMP case reorders.
		const sa = ca >= 0xd800 && ca <= 0xdfff;
		const sb = cb >= 0xd800 && cb <= 0xdfff;
		if (sa !== sb) {
			if (sa) return cb >= 0xe000 ? 1 : ca - cb;
			return ca >= 0xe000 ? -1 : ca - cb;
		}
		return ca - cb;
	}
	return a.length - b.length;
}
