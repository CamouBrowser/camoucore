/**
 * Mirrors python/camoucat/tests/test_cpu_pin_failure.py: a launch whose CPU pin
 * cannot be applied says so (daijro/camoucat#1085). The identity already
 * reports the pinned core count, so a launch that went on unpinned without a
 * word left a page measuring the host's cores instead.
 */
import type { BrowserType } from "playwright-core";
import { expect, it, vi } from "vitest";

// taskset is there (-V) and refuses to pin, as it does in a restricted cgroup.
vi.mock("node:child_process", async (importOriginal) => ({
	...(await importOriginal<typeof import("node:child_process")>()),
	execFileSync: (command: string, args: string[]) => {
		if (command === "taskset" && args[0] === "-V") return "taskset";
		throw new Error(`${command} failed`);
	},
}));

const cpuAffinity = await import("../../core/src/cpu_affinity.js");
const { recordWarnings } = await import("../../core/src/warnings.js");
const { NewBrowser } = await import("../src/sync_api.js");

class Boom extends Error {}

it.runIf(process.platform === "linux")(
	"warns when the driver cannot be pinned",
	async () => {
		expect(cpuAffinity.hostCoreCount()).toBeGreaterThan(2);
		const playwright = {
			launch: async () => {
				throw new Boom();
			},
		} as unknown as BrowserType;
		const { error, warnings } = await recordWarnings(() =>
			NewBrowser(playwright, {
				from_options: {
					env: {
						CAMOU_CONFIG_1: JSON.stringify({
							"navigator.hardwareConcurrency": 2,
						}),
					},
				},
			}),
		);
		expect(error).toBeInstanceOf(Boom);
		const leaks = warnings.filter((w) => w.category === "LeakWarning");
		expect(leaks).toHaveLength(1);
		expect(leaks[0].message).toContain("pinned to the 2 CPU cores");
	},
);

it.runIf(process.platform === "linux")(
	"does not pin when the caller turns it off",
	async () => {
		const playwright = {
			launch: async () => {
				throw new Boom();
			},
		} as unknown as BrowserType;
		const { error, warnings } = await recordWarnings(() =>
			NewBrowser(playwright, {
				pin_cpu_cores: false,
				from_options: {
					env: {
						CAMOU_CONFIG_1: JSON.stringify({
							"navigator.hardwareConcurrency": 2,
						}),
					},
				},
			}),
		);
		expect(error).toBeInstanceOf(Boom);
		expect(warnings.filter((w) => w.category === "LeakWarning")).toHaveLength(
			0,
		);
	},
);
