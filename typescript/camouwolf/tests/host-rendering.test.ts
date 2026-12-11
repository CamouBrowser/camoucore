/**
 * Mirrors python/camouwolf/tests/test_host_rendering.py: the host GPU probe's
 * deadline is the launcher's own setting (camoucore#30).
 */
import { chromium } from "playwright-core";
import { afterEach, expect, it, vi } from "vitest";
import { HOST_GPU_PROBE_TIMEOUT_MS, hostGpu } from "../src/host_rendering.js";

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllEnvs();
	vi.useRealTimers();
});

it("a probe that never answers times out at the environment's deadline", async () => {
	vi.stubEnv("CAMOUWOLF_GPU_PROBE_TIMEOUT_S", "120");
	vi.useFakeTimers();
	vi.spyOn(chromium, "launch").mockImplementation(
		() => new Promise(() => undefined),
	);
	const pending = hostGpu("/nonexistent/slow-host-camouwolf", true, {}, []);
	let settled = false;
	const rejected = expect(
		pending.finally(() => {
			settled = true;
		}),
	).rejects.toThrow(/timed out after 120 s .*CAMOUWOLF_GPU_PROBE_TIMEOUT_S/);

	await vi.advanceTimersByTimeAsync(HOST_GPU_PROBE_TIMEOUT_MS);
	expect(settled).toBe(false);
	await vi.advanceTimersByTimeAsync(120_000 - HOST_GPU_PROBE_TIMEOUT_MS);
	await rejected;
});
