/**
 * The CPython / orjson behaviours the identity layer reproduces bit-for-bit
 * (core/src/pycompat.ts), with the Python exceptions they raise.
 */

export * from "../../core/src/pycompat.js";
export { KeyError, NotImplementedError, ValueError } from "./exceptions.js";
