/**
 * A launcher under the name it had before a rename (Product.aliases).
 *
 * Twin of python/core/src/launcher/alias.py. package.json exports
 * `camoucore/<alias>/*.js` from the launcher's own files, and Node loads a
 * file once whatever specifier reaches it, so the alias's modules are the
 * launcher's. Only its entry point and its command are files of their own:
 * each re-exports or runs the launcher's, after warnRenamed().
 */
import type { Product } from "../product.js";

/** What importing or running the launcher under its old name `alias` warns. */
export function renamedMessage(alias: string, product: Product): string {
	const name = product.name;
	const old = alias.charAt(0).toUpperCase() + alias.slice(1);
	return (
		`${old} is now ${product.title}. Install the \`${name}\` package and use \`${name}\` ` +
		`where you used \`${alias}\`: \`import ${name}\`, the \`${name}\` command and ${name.toUpperCase()}_* ` +
		`environment variables. The \`${alias}\` name still works for now.`
	);
}

const warned = new Set<string>();

/** Warn, once per process, that `alias` is `product`'s old name. */
export async function warnRenamed(
	alias: string,
	product: Product,
): Promise<void> {
	if (warned.has(alias)) return;
	warned.add(alias);
	process.emitWarning(renamedMessage(alias, product), {
		type: "DeprecationWarning",
		code: `${alias.toUpperCase()}_RENAMED`,
	});
	// Node writes the warning on the next tick: a command that exits at once
	// (`--help`) would otherwise end before it is shown.
	await new Promise((resolve) => process.nextTick(resolve));
}
