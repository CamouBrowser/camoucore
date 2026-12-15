/**
 * Narrowing an accessibility tree to what the agent asked for, so a large page
 * is not read whole for every question about it.
 */

/** Containers that only nest other elements: no name, no value, no text. */
const BARE =
	/^- (generic|group|none|presentation|list|listitem|rowgroup)( \[ref=\w+\])?:?$/;

const indentOf = (line: string) => line.length - line.trimStart().length;

/** What a snapshot said an element was: its role and accessible name. */
export interface RefTarget {
	role: string;
	name: string;
}

/**
 * Each named element's ref in `tree`, with its role and name: what finds the
 * element again once the page has replaced its node, which a ref alone cannot.
 * A line is `- role "name" [attr]... [ref=e12]...`, quoted whole in single
 * quotes when YAML needs it (a name holding ": ", say).
 */
export function refTargets(tree: string): Map<string, RefTarget> {
	const targets = new Map<string, RefTarget>();
	for (const raw of tree.split("\n")) {
		let line = raw.trim();
		if (!line.startsWith("- ")) continue;
		line = line.slice(2);
		const quoted = /^'(.*)'(:?)$/.exec(line);
		if (quoted) line = quoted[1].replaceAll("''", "'") + quoted[2];
		const match = /^([a-z]+) ("(?:[^"\\]|\\.)*")((?: \[[^\]]*\])*)/.exec(line);
		if (!match) continue;
		const ref = /\[ref=([^\]]+)\]/.exec(match[3])?.[1];
		if (!ref) continue;
		let name: string;
		try {
			name = JSON.parse(match[2]);
		} catch {
			continue;
		}
		if (name) targets.set(ref, { role: match[1], name });
	}
	return targets;
}

/**
 * The lines of `tree` that contain `needle`, ignoring case, each under its
 * ancestors so it is clear where it sits. Ancestors that are only containers
 * are left out, since they say nothing and a deep page has many of them.
 */
export function findInTree(tree: string, needle: string): string {
	const lines = tree.split("\n");
	const wanted = needle.toLowerCase();
	const keep = new Set<number>();
	lines.forEach((line, index) => {
		if (!line.toLowerCase().includes(wanted)) return;
		keep.add(index);
		let level = indentOf(line);
		for (let above = index - 1; above >= 0 && level > 0; above--) {
			const candidate = lines[above];
			const depth = indentOf(candidate);
			if (depth >= level || !candidate.trim()) continue;
			level = depth;
			if (!BARE.test(candidate.trim())) keep.add(above);
		}
	});
	return [...keep]
		.sort((a, b) => a - b)
		.map((index) => lines[index])
		.join("\n");
}
