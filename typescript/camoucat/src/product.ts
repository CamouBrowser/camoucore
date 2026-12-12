/**
 * Camoucat as camoucore sees it: its name, cache directory and environment
 * variable prefix (CAMOUCAT_*), on the Firefox engine.
 *
 * TypeScript twin of python/camoucat/src/product.py.
 */
import { FIREFOX, Product } from "../../core/src/product.js";

// Camoucat was Camoufox: camoucore/camoufox is this launcher, and what an
// install made under that name has (CAMOUFOX_* variables, the camoufox
// folders, a camoufox-bin build) is still found.
export const PRODUCT = new Product("camoucat", "Camoucat", FIREFOX, [
	"camoufox",
]);
