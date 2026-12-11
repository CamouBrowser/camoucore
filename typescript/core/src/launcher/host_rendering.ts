/**
 * Reading what the host's GPU reports through a launcher's browser: the
 * deadline a probe runs under and the readings it remembers.
 *
 * TypeScript twin of python/core/src/launcher/host_rendering.py. Python runs
 * the probe in a child interpreter (its sync API cannot start inside a running
 * loop); Node has no such limit, so each launcher's probe runs in-process,
 * under `within`'s deadline.
 */

import { ValueError } from "../exceptions.js";
import type { Product } from "../product.js";

/** A GPU as WEBGL_debug_renderer_info reports it: [vendor, renderer]. */
export type Gpu = [string, string];

/**
 * A display that accepts TCP but never completes the X handshake leaves the
 * browser's launch waiting forever; the probe is given this long. A slow or
 * loaded machine has needed nearly all of it (28.6 s, camoucore#30), so
 * <NAME>_GPU_PROBE_TIMEOUT_S (in seconds) overrides it.
 */
export const HOST_GPU_PROBE_TIMEOUT_MS = 30_000;
export const HOST_GPU_PROBE_TIMEOUT_KEY = "GPU_PROBE_TIMEOUT_S";

/**
 * How many milliseconds the launcher's probe is given: `defaultMs`, or what
 * <NAME>_GPU_PROBE_TIMEOUT_S says.
 */
export function probeTimeoutMs(
	product: Product,
	defaultMs: number = HOST_GPU_PROBE_TIMEOUT_MS,
): number {
	const name = product.envVar(HOST_GPU_PROBE_TIMEOUT_KEY);
	const value = (process.env[name] ?? "").trim();
	if (!value) return defaultMs;
	const seconds = Number(value);
	if (!(Number.isFinite(seconds) && seconds > 0))
		throw new ValueError(
			`${name} must be a number of seconds above 0, not '${value}'.`,
		);
	return seconds * 1000;
}

/** What a probe that ran out of time tells the caller to look at. */
export function probeTimeoutMessage(
	product: Product,
	timeoutMs: number,
	executablePath: string,
	env: Record<string, string>,
): string {
	const display = process.platform === "linux" ? env.DISPLAY : undefined;
	let message = `Host GPU probe timed out after ${timeoutMs / 1000} s while launching ${executablePath}`;
	if (display) message += ` (DISPLAY=${display})`;
	message += ". The browser did not answer the WebGL probe. ";
	if (display) message += "Check that the display accepts X connections. ";
	return (
		message +
		`On a slow or loaded machine, set ${product.envVar(HOST_GPU_PROBE_TIMEOUT_KEY)} ` +
		"to the seconds the probe may take."
	);
}

/** `promise`, or a rejection with `message` once `timeoutMs` has passed. */
export function within<T>(
	promise: Promise<T>,
	timeoutMs: number,
	message: string,
): Promise<T> {
	return new Promise<T>((resolve, reject) => {
		const timer = setTimeout(() => reject(new Error(message)), timeoutMs);
		timer.unref();
		promise.then(
			(value) => {
				clearTimeout(timer);
				resolve(value);
			},
			(error) => {
				clearTimeout(timer);
				reject(error);
			},
		);
	});
}

const probes = new Map<string, Promise<Gpu | null>>();

/**
 * The reading `key` names, from `read()` the first time. A reading is
 * remembered, not a failure: the next call tries again.
 */
export function remembered(
	key: string,
	read: () => Promise<Gpu | null>,
): Promise<Gpu | null> {
	let gpu = probes.get(key);
	if (!gpu) {
		gpu = read();
		gpu.catch(() => probes.delete(key));
		probes.set(key, gpu);
	}
	return gpu;
}
