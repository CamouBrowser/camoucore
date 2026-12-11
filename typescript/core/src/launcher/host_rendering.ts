/**
 * Reading what the host's GPU reports through a launcher's browser: the
 * deadline a probe runs under and the readings it remembers.
 *
 * TypeScript twin of python/core/src/launcher/host_rendering.py. Python runs
 * the probe in a child interpreter (its sync API cannot start inside a running
 * loop); Node has no such limit, so each launcher's probe runs in-process,
 * under `within`'s deadline.
 */

/** A GPU as WEBGL_debug_renderer_info reports it: [vendor, renderer]. */
export type Gpu = [string, string];

/**
 * A display that accepts TCP but never completes the X handshake leaves the
 * browser's launch waiting forever; the probe is given this long.
 */
export const HOST_GPU_PROBE_TIMEOUT_MS = 30_000;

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
