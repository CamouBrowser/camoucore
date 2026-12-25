/**
 * Shared setup for model-backed tests: the model bundled with browserforge-js (or
 * BROWSERFORGE_DATA). A model that cannot be loaded is a missing prerequisite.
 */
import { ensureModel } from "../../core/src/browserforge-model.js";
import "../src/paths.js";
import { prerequisite } from "./prereq.js";

async function prepare(): Promise<{ ok: boolean; reason?: string }> {
	try {
		await ensureModel();
		return { ok: true };
	} catch (e) {
		const reason = `could not be loaded: ${(e as Error).message}`;
		prerequisite("browserforge model", false, reason);
		return { ok: false, reason };
	}
}

/** Resolved once per test file (vitest isolates files). */
export const MODEL = await prepare();
