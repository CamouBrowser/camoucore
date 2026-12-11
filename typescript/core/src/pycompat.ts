/**
 * CPython behaviours the launchers reproduce exactly, so the same inputs give
 * the same result in Python and TypeScript: string order, and repr() and str()
 * of a JSON-like value (and of floats, as CPython and orjson print them). A
 * launcher's pycompat.ts holds the rest (its identity layer's orjson bytes,
 * crc32, float sums).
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

/** A Python float whose value happens to be integral (1.0, 3.4e38...). */
export class PyFloat {
	constructor(public readonly value: number) {}

	valueOf(): number {
		return this.value;
	}

	toJSON(): number {
		return this.value;
	}

	toString(): string {
		return formatPyFloatRepr(this.value);
	}
}

/** Shortest round-trip digits and decimal exponent of a finite, non-zero x. */
function shortestDigits(x: number): { digits: string; exp: number } {
	const [mantissa, exponent] = Math.abs(x).toExponential().split("e");
	return { digits: mantissa.replace(".", ""), exp: Number(exponent) };
}

function fixedNotation(digits: string, exp: number): string {
	if (exp >= 0) {
		if (digits.length <= exp + 1) {
			return `${digits}${"0".repeat(exp + 1 - digits.length)}.0`;
		}
		return `${digits.slice(0, exp + 1)}.${digits.slice(exp + 1)}`;
	}
	return `0.${"0".repeat(-exp - 1)}${digits}`;
}

function sciMantissa(digits: string): string {
	return digits.length === 1 ? digits : `${digits[0]}.${digits.slice(1)}`;
}

/** A float exactly as orjson serializes it. */
export function formatOrjsonFloat(x: number): string {
	if (!Number.isFinite(x)) return "null";
	if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
	const sign = x < 0 ? "-" : "";
	const { digits, exp } = shortestDigits(x);
	if (exp >= -5 && exp < 16) return sign + fixedNotation(digits, exp);
	return `${sign}${sciMantissa(digits)}e${exp < 0 ? "-" : "+"}${Math.abs(exp)}`;
}

/** repr(float) / str(float) in CPython. */
export function formatPyFloatRepr(x: number): string {
	if (Number.isNaN(x)) return "nan";
	if (!Number.isFinite(x)) return x > 0 ? "inf" : "-inf";
	if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
	const sign = x < 0 ? "-" : "";
	const { digits, exp } = shortestDigits(x);
	if (exp >= -4 && exp < 16) return sign + fixedNotation(digits, exp);
	const e = Math.abs(exp).toString().padStart(2, "0");
	return `${sign}${sciMantissa(digits)}e${exp < 0 ? "-" : "+"}${e}`;
}

const NON_PRINTABLE = /[\p{C}\p{Z}]/u;

/** repr() of a str. */
export function pyStrRepr(s: string): string {
	const quote = s.includes("'") && !s.includes('"') ? '"' : "'";
	let out = quote;
	for (const ch of s) {
		const cp = ch.codePointAt(0) as number;
		if (ch === quote || ch === "\\") out += `\\${ch}`;
		else if (ch === "\t") out += "\\t";
		else if (ch === "\n") out += "\\n";
		else if (ch === "\r") out += "\\r";
		else if (cp < 0x20 || cp === 0x7f)
			out += `\\x${cp.toString(16).padStart(2, "0")}`;
		else if (ch !== " " && NON_PRINTABLE.test(ch)) {
			if (cp <= 0xff) out += `\\x${cp.toString(16).padStart(2, "0")}`;
			else if (cp <= 0xffff) out += `\\u${cp.toString(16).padStart(4, "0")}`;
			else out += `\\U${cp.toString(16).padStart(8, "0")}`;
		} else out += ch;
	}
	return out + quote;
}

function pyNumberStr(value: number): string {
	if (Number.isSafeInteger(value)) return String(value);
	return formatPyFloatRepr(value);
}

/** repr() of a JSON-like value. */
export function pyRepr(value: unknown): string {
	if (typeof value === "string") return pyStrRepr(value);
	if (Array.isArray(value)) return `[${value.map(pyRepr).join(", ")}]`;
	if (value instanceof PyFloat) return formatPyFloatRepr(value.value);
	if (value !== null && typeof value === "object") {
		const entries =
			value instanceof Map ? [...value.entries()] : Object.entries(value);
		return `{${entries.map(([k, v]) => `${pyRepr(k)}: ${pyRepr(v)}`).join(", ")}}`;
	}
	return pyStr(value);
}

/** str() of a JSON-like value. */
export function pyStr(value: unknown): string {
	if (value === null || value === undefined) return "None";
	if (value === true) return "True";
	if (value === false) return "False";
	if (typeof value === "string") return value;
	if (typeof value === "bigint") return value.toString();
	if (typeof value === "number") return pyNumberStr(value);
	if (value instanceof PyFloat) return formatPyFloatRepr(value.value);
	return pyRepr(value);
}
