import { describe, expect, it } from "vitest";

import { findInTree, refTargets } from "../../src/mcp/tree.js";

describe("findInTree", () => {
	const tree = [
		'- navigation "Menu" [ref=e1]:',
		'  - link "Home" [ref=e2]',
		"- main [ref=e3]:",
		"  - generic [ref=e4]:",
		"    - list [ref=e5]:",
		"      - listitem [ref=e6]: Invoice 2026-04",
		"      - listitem [ref=e7]: Invoice 2026-05",
		'  - button "Download invoice" [ref=e8]',
	].join("\n");

	it("keeps each match under its named ancestors, once each", () => {
		expect(findInTree(tree, "INVOICE")).toBe(
			[
				"- main [ref=e3]:",
				"      - listitem [ref=e6]: Invoice 2026-04",
				"      - listitem [ref=e7]: Invoice 2026-05",
				'  - button "Download invoice" [ref=e8]',
			].join("\n"),
		);
	});

	it("is empty when nothing matches", () => {
		expect(findInTree(tree, "receipt")).toBe("");
	});

	it("keeps a matching container even though bare ones are dropped as context", () => {
		expect(findInTree(tree, "ref=e4")).toBe(
			["- main [ref=e3]:", "  - generic [ref=e4]:"].join("\n"),
		);
	});
});

describe("refTargets", () => {
	it("reads each named element's role and name, in any frame", () => {
		const tree = [
			"- iframe [ref=e2]:",
			'  - link "Create bucket" [ref=f1e3] [cursor=pointer]',
			'  - option "cfp-data-prod" [selected] [ref=f1e8]',
			'  - combobox "Buckets" [expanded] [active] [ref=f1e6]: data',
			'  - button "Say \\"hi\\"" [ref=e9]',
		].join("\n");
		expect([...refTargets(tree)]).toEqual([
			["f1e3", { role: "link", name: "Create bucket" }],
			["f1e8", { role: "option", name: "cfp-data-prod" }],
			["f1e6", { role: "combobox", name: "Buckets" }],
			["e9", { role: "button", name: 'Say "hi"' }],
		]);
	});

	it("unquotes a line YAML had to quote", () => {
		const tree = `  - 'radio "Read & Write: it''s all" [checked] [ref=f58e1287]'`;
		expect(refTargets(tree).get("f58e1287")).toEqual({
			role: "radio",
			name: "Read & Write: it's all",
		});
	});

	it("leaves out what has no name to find it by", () => {
		const tree = ["- textbox [ref=e4]", "- generic [ref=e5]: text"].join("\n");
		expect(refTargets(tree).size).toBe(0);
	});
});
