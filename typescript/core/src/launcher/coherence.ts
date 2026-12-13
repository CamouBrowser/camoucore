/**
 * The machinery of a launcher's whole-identity coherence rules, and the rules
 * every engine's identities share.
 *
 * TypeScript twin of python/core/src/launcher/coherence.py.
 *
 * A launcher's coherence module lists its rules (`Rule`: a check, and a repair
 * where a correct value is determined) and binds them to a `Coherence`, whose
 * `validate()` reports what an identity still breaks and `apply()` repairs what
 * it can. The rules about a screen's shape and bounds hold whatever browser
 * claims the screen, so they are here; the rest are the engine's.
 */
import { num, pyStr, pyTruthy } from "../pycompat.js";

type Config = Record<string, any>;

export interface Violation {
	rule: string;
	detail: string;
	/**
	 * The caller's own keys that the repair would have changed, and which were
	 * kept as passed instead. Empty when nothing of the caller's is involved.
	 */
	kept: string[];
}

export interface Rule {
	name: string;
	/** Returns a description of the breakage, or null when the identity holds. */
	check: (config: Config, targetOs: string) => string | null;
	/** Repairs the identity in place. null where no correct value is determined. */
	repair: ((config: Config, targetOs: string) => void) | null;
	/**
	 * Keys the repair only adjusts to stay consistent with what it repairs. A
	 * caller who set any of them keeps all of them as they were, the repair
	 * itself still runs, and they never block it.
	 */
	adjusts?: readonly string[];
}

export function isNone(value: unknown): boolean {
	return value === null || value === undefined;
}

export function renderer(config: Config): string {
	const r = config["webGl:renderer"];
	return pyTruthy(r) ? pyStr(r) : "";
}

/** The CSS geometry a ratio scales: device pixels / devicePixelRatio. */
export const CSS_GEOMETRY_KEYS: readonly string[] = [
	"screen.width",
	"screen.height",
	"screen.availWidth",
	"screen.availHeight",
	"screen.availLeft",
	"screen.availTop",
	"window.outerWidth",
	"window.outerHeight",
	"window.innerWidth",
	"window.innerHeight",
	"window.screenX",
	"window.screenY",
];

export function checkScreenShape(
	config: Config,
	_targetOs: string,
): string | null {
	const width = config["screen.width"];
	const height = config["screen.height"];
	if (!pyTruthy(width) || !pyTruthy(height)) return null;
	if (num(height) > num(width)) {
		return `portrait screen ${pyStr(width)}x${pyStr(height)}; desktop panels are landscape`;
	}
	if (num(width) < 1024) {
		return `screen ${pyStr(width)}x${pyStr(height)} is smaller than any current desktop panel`;
	}
	return null;
}

export function checkAvailBounds(
	config: Config,
	_targetOs: string,
): string | null {
	const width = config["screen.width"];
	const height = config["screen.height"];
	const availW = config["screen.availWidth"];
	const availH = config["screen.availHeight"];
	if (pyTruthy(width) && pyTruthy(availW) && num(availW) > num(width)) {
		return `screen.availWidth ${pyStr(availW)} exceeds screen.width ${pyStr(width)}`;
	}
	if (pyTruthy(height) && pyTruthy(availH) && num(availH) > num(height)) {
		return `screen.availHeight ${pyStr(availH)} exceeds screen.height ${pyStr(height)}`;
	}
	// The browser places the claimed screen at 0,0, so its available area must
	// lie inside it. A secondary monitor's recording starts it at the
	// monitor's desktop offset (availLeft 1920, or -1920 left of the primary),
	// and Firefox then keeps popups inside an area the screen does not have.
	for (const [edge, size, total] of availEdges(config)) {
		const start = config[`screen.avail${edge}`];
		const extent = config[`screen.avail${size}`];
		if (pyTruthy(start) && num(start) < 0) {
			return `screen.avail${edge} ${pyStr(start)} starts before the screen`;
		}
		if (
			pyTruthy(total) &&
			pyTruthy(start) &&
			pyTruthy(extent) &&
			num(start) + num(extent) > num(total)
		) {
			return `screen.avail${edge} ${pyStr(start)} + avail${size} ${pyStr(extent)} runs past screen.${size.toLowerCase()} ${pyStr(total)}`;
		}
	}
	return null;
}

function availEdges(config: Config): [string, string, unknown][] {
	return [
		["Left", "Width", config["screen.width"]],
		["Top", "Height", config["screen.height"]],
	];
}

export function repairAvailBounds(config: Config, _targetOs: string): void {
	const width = config["screen.width"];
	const height = config["screen.height"];
	const availW =
		"screen.availWidth" in config ? config["screen.availWidth"] : 0;
	const availH =
		"screen.availHeight" in config ? config["screen.availHeight"] : 0;
	if (pyTruthy(width) && num(availW) > num(width))
		config["screen.availWidth"] = width;
	if (pyTruthy(height) && num(availH) > num(height))
		config["screen.availHeight"] = height;
	// The area keeps its size and moves onto the screen: to its far edge, so
	// its inset is the one a primary monitor with that panel reports, or to 0.
	for (const [edge, size, total] of availEdges(config)) {
		let start = config[`screen.avail${edge}`];
		const extent = config[`screen.avail${size}`];
		if (pyTruthy(start) && num(start) < 0) {
			config[`screen.avail${edge}`] = start = 0;
		}
		if (
			pyTruthy(total) &&
			pyTruthy(start) &&
			pyTruthy(extent) &&
			num(start) + num(extent) > num(total)
		) {
			config[`screen.avail${edge}`] = num(total) - num(extent);
		}
	}
}

/** Whether the screen is one no desktop reports (portrait, or tiny). */
export function screenIsImplausible(config: Config): boolean {
	return checkScreenShape(config, "") !== null;
}

/**
 * Turn a portrait screen landscape, keeping the panel's own dimensions.
 *
 * A recorded 1440x2560 screen is a phone panel, or a desktop one captured
 * while rotated. Either way a desktop identity that claims it is answering a
 * `matchMedia('(orientation: portrait)')` the way no desktop does, so the axes
 * are swapped rather than the numbers invented. Run before the window clamps,
 * which then bound the window to the new screen.
 */
export function repairScreenOrientation(config: Config): boolean {
	const width = config["screen.width"];
	const height = config["screen.height"];
	if (!pyTruthy(width) || !pyTruthy(height) || num(height) <= num(width))
		return false;
	config["screen.width"] = height;
	config["screen.height"] = width;
	const availW = config["screen.availWidth"];
	const availH = config["screen.availHeight"];
	if (pyTruthy(availW) && pyTruthy(availH)) {
		config["screen.availWidth"] = availH;
		config["screen.availHeight"] = availW;
	}
	return true;
}

/** The `keys` whose presence or value differs between `before` and `after`. */
export function changed(
	before: Config,
	after: Config,
	keys: ReadonlySet<string>,
): string[] {
	return [...keys]
		.filter(
			(k) =>
				k in before !== k in after ||
				JSON.stringify(before[k]) !== JSON.stringify(after[k]),
		)
		.sort();
}

/** A launcher's rules, run in their order. */
export class Coherence {
	constructor(readonly rules: readonly Rule[]) {}

	/** Every invariant this identity breaks. Empty means coherent. */
	validate = (config: Config, targetOs: string): Violation[] => {
		const violations: Violation[] = [];
		for (const rule of this.rules) {
			const detail = rule.check(config, targetOs);
			if (detail) violations.push({ rule: rule.name, detail, kept: [] });
		}
		return violations;
	};

	/**
	 * Repair what is determined, and report what is left. A rule with no repair
	 * -- a Windows GPU on a macOS identity, a portrait screen -- cannot be
	 * corrected without inventing a machine, so it is returned for the caller to
	 * decide about. The caller that draws the identity can simply draw again.
	 *
	 * `keep` names the keys the caller set. A repair that would change one of
	 * them is not made: the caller's value stands, and the violation comes back
	 * with those keys in `kept` so the launcher can warn about it (#956). A
	 * repair that only touches other keys (growing outerHeight to fit a caller's
	 * innerHeight) still runs.
	 */
	apply = (
		config: Config,
		targetOs: string,
		keep: ReadonlySet<string> = new Set(),
	): Violation[] => {
		const kept = new Map<string, string[]>();
		for (const rule of this.rules) {
			if (!rule.repair || !rule.check(config, targetOs)) continue;
			const repaired: Config = { ...config };
			rule.repair(repaired, targetOs);
			if (rule.adjusts?.some((key) => keep.has(key))) {
				for (const key of rule.adjusts) {
					if (key in config) repaired[key] = config[key];
					else delete repaired[key];
				}
			}
			const blocked = changed(config, repaired, keep);
			if (blocked.length) {
				kept.set(rule.name, blocked);
			} else {
				for (const key of Object.keys(config))
					if (!(key in repaired)) delete config[key];
				Object.assign(config, repaired);
			}
		}
		return this.validate(config, targetOs).map((v) => ({
			...v,
			kept: kept.get(v.rule) ?? [],
		}));
	};
}
