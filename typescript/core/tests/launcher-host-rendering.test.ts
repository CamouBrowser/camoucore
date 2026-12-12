/**
 * Mirrors python/core/tests/test_host_rendering.py: the host GPU probe's
 * deadline, and what it says when the deadline passes. The 30 s were a
 * constant, a slow or loaded machine has needed nearly all of them, and a
 * Windows launch that ran out was told to check its X display (camoucore#30).
 */
import { afterEach, expect, it, vi } from "vitest";
import { ValueError } from "../src/exceptions.js";
import {
	HOST_GPU_PROBE_TIMEOUT_MS,
	probeTimeoutMessage,
	probeTimeoutMs,
} from "../src/launcher/host_rendering.js";
import { FIREFOX, Product } from "../src/product.js";

const ENV_VAR = "CAMOUTEST_GPU_PROBE_TIMEOUT_S";
const product = new Product("camoutest", "Camoutest", FIREFOX);
const platform = process.platform;

function onPlatform(name: NodeJS.Platform): void {
	Object.defineProperty(process, "platform", { value: name });
}

afterEach(() => {
	vi.unstubAllEnvs();
	onPlatform(platform);
});

it("gives the probe thirty seconds unless the launcher says otherwise", () => {
	vi.stubEnv(ENV_VAR, undefined);
	expect(HOST_GPU_PROBE_TIMEOUT_MS).toBe(30_000);
	expect(probeTimeoutMs(product)).toBe(30_000);
	expect(probeTimeoutMs(product, 5_000)).toBe(5_000);
});

it.each([
	["120", 120_000],
	[" 45.5 ", 45_500],
	["", 30_000],
])("reads the timeout from the environment (%j)", (value, ms) => {
	vi.stubEnv(ENV_VAR, value);
	expect(probeTimeoutMs(product)).toBe(ms);
});

it.each([
	"soon",
	"0",
	"-3",
	"inf",
	"nan",
])("refuses a timeout that is not a positive number (%j)", (value) => {
	vi.stubEnv(ENV_VAR, value);
	expect(() => probeTimeoutMs(product)).toThrow(ValueError);
	expect(() => probeTimeoutMs(product)).toThrow(
		`${ENV_VAR} must be a number of seconds above 0`,
	);
});

it("a timeout on Linux names the X display and the setting", () => {
	onPlatform("linux");
	const message = probeTimeoutMessage(product, 30_000, "/opt/browser", {
		DISPLAY: ":99",
	});
	expect(message).toMatch(
		/^Host GPU probe timed out after 30 s while launching \/opt\/browser \(DISPLAY=:99\)\. /,
	);
	expect(message).toContain("Check that the display accepts X connections.");
	expect(message).toContain(ENV_VAR);
});

it.each([
	["win32", { DISPLAY: ":0" }],
	["darwin", { DISPLAY: ":0" }],
	["linux", {}],
] as [
	NodeJS.Platform,
	Record<string, string>,
][])("a timeout names no X display where the browser uses none (%s %j)", (os, env) => {
	onPlatform(os);
	const message = probeTimeoutMessage(product, 120_000, "/opt/browser", env);
	expect(message).toMatch(
		/^Host GPU probe timed out after 120 s while launching \/opt\/browser\. /,
	);
	expect(message).not.toContain("X connections");
	expect(message).not.toContain("DISPLAY");
	expect(message).toContain(ENV_VAR);
});
