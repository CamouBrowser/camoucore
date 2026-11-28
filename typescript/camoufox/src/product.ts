/**
 * Camoufox as camoucore sees it: its name, cache directory and environment
 * variable prefix (CAMOUFOX_*), on the Firefox engine.
 *
 * TypeScript twin of python/camoufox/src/product.py.
 */
import { FIREFOX, Product } from "../../core/src/product.js";

export const PRODUCT = new Product("camoufox", "Camoufox", FIREFOX);
