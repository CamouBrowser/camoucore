/** parsePyJson types numbers as Python's json.loads does, on every Node.js the package supports. */
import { describe, expect, it } from "vitest";
import { PyFloat, parsePyJson, parsePyJsonTagged } from "../src/pycompat.js";

// parsePyJson takes the path this runtime needs; the tagged one is Node 20's.
describe.each([
	["parsePyJson", parsePyJson],
	["parsePyJsonTagged", parsePyJsonTagged],
])("%s", (_name, parse) => {
	it.each<[string, unknown]>([
		["1", 1],
		["-0", -0],
		["2.5", 2.5],
		["1.0", new PyFloat(1)],
		["-3.0", new PyFloat(-3)],
		["1e2", new PyFloat(100)],
		["1E+2", new PyFloat(100)],
		["9007199254740991", 9007199254740991],
		["5044934529875982190", 5044934529875982190n],
		["-5044934529875982190", -5044934529875982190n],
		["true", true],
		["null", null],
		['"1.0"', "1.0"],
	])("%s", (text, want) => {
		expect(parse(text)).toStrictEqual(want);
	});

	it("types numbers at any depth, whatever the keys", () => {
		expect(
			parse('{"b": [1.0, {"2": 2.0, "1": 1}], "1.0": 3.0, "a" : 4 }'),
		).toStrictEqual({
			b: [new PyFloat(1), { "2": new PyFloat(2), "1": 1 }],
			"1.0": new PyFloat(3),
			a: 4,
		});
	});

	it("leaves numbers inside strings alone, past escaped quotes and backslashes", () => {
		const text = String.raw`{"a": "x \" 1.0", "b": "\\", "c": 2.0, "d": "\u0031.0"}`;
		expect(parse(text)).toStrictEqual({
			a: 'x " 1.0',
			b: "\\",
			c: new PyFloat(2),
			d: "1.0",
		});
	});

	it("keeps a string that looks like its own tag", () => {
		const text = String.raw`["py-number:7.0", "\u0070y-number:8.0", "_py-number:9.0", 1.0]`;
		expect(parse(text)).toStrictEqual([
			"py-number:7.0",
			"py-number:8.0",
			"_py-number:9.0",
			new PyFloat(1),
		]);
	});

	it("reads a multi-megabyte string", () => {
		const long = "1.0 ".repeat(1 << 20);
		expect(parse(JSON.stringify([long]).replace("]", ",1.0]"))).toStrictEqual([
			long,
			new PyFloat(1),
		]);
	});

	it.each([
		"01.0",
		"1.",
		"[1.0,]",
		"{1.0: 2}",
		"",
		"1.0 2.0",
	])("refuses %j", (text) => {
		expect(() => parse(text)).toThrow(SyntaxError);
	});
});
