/**
 * Camoufox as camoucore sees it: its name, cache directory and environment
 * variable prefix (CAMOUFOX_*), on the Firefox engine.
 *
 * TypeScript twin of python/camoufox/src/product.py.
 */
import { FIREFOX, Product } from "../../core/src/product.js";

// camoucat: the name Camoufox is moving to; camoucore/camoucat is this launcher.
export const PRODUCT = new Product("camoufox", "Camoufox", FIREFOX, [
	"camoucat",
]);
