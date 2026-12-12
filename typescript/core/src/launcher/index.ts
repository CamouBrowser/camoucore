/**
 * The launcher code camoucat and camouwolf share. TypeScript twin of
 * python/core/src/launcher/, whose __init__.py says how it is built: code
 * here never names a launcher; what differs comes from the launcher's
 * Product, from hooks into its own modules passed to a binding class, or
 * from its data files. A launcher instantiates each binding once and
 * re-exports its members under the names its module always exported:
 *
 *     // <launcher>/src/browser-pin.ts
 *     const PINS = new BrowserPins(PRODUCT, ownFile, import.meta.url);
 *     export const { pinFile, loadPin, effectivePin } = PINS;
 *
 * Bound members are arrow-function fields, so they destructure. A class the
 * launcher's users instantiate (FallbackWarning, GpuDisplay) is subclassed in
 * the launcher with its binding as a static field (`static messages`,
 * `static virtualGpu`). Tests of the
 * shared behaviour live in core/tests/, run for a Firefox and a Chromium test
 * product (core/tests/launcher.ts).
 *
 * The modules are imported one by one (`launcher/server.js`, ...): this
 * index only documents the folder.
 */
export {};
