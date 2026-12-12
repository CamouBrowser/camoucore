/**
 * Mirrors the failure tests of python/core/tests/test_cpu_affinity.py: a pin
 * the OS refuses is a failure and a LeakWarning, where it used to read the
 * same as nothing to narrow (daijro/camoufox#1085).
 */
import { afterEach, expect, it, vi } from "vitest";

/** What each command answers: a string is its output, null a failure. */
const answers = vi.hoisted(() => ({
	run: (_command: string, _args: string[]): string | null => null,
}));

vi.mock("node:child_process", () => ({
	execFileSync: (command: string, args: string[]) => {
		const output = answers.run(command, args);
		if (output === null) throw new Error(`${command} failed`);
		return output;
	},
}));

const cpuAffinity = await import("../src/cpu_affinity.js");
const { recordWarnings } = await import("../src/warnings.js");

const platform = process.platform;

function onPlatform(name: NodeJS.Platform): void {
	Object.defineProperty(process, "platform", { value: name });
}

afterEach(() => onPlatform(platform));

async function expectFailure(pid: number, count: number, reason: RegExp) {
	expect(() => cpuAffinity.pin(pid, count)).toThrow(cpuAffinity.PinFailed);
	expect(() => cpuAffinity.pin(pid, count)).toThrow(reason);
	const { result, warnings } = await recordWarnings(() =>
		cpuAffinity.pinDriver(pid, count),
	);
	expect(result).toBeNull();
	expect(warnings).toHaveLength(1);
	expect(warnings[0].category).toBe("LeakWarning");
	expect(warnings[0].message).toContain(`pinned to the ${count} CPU cores`);
	expect(warnings[0].message).toMatch(reason);
}

it("stays silent when there is nothing to narrow", async () => {
	onPlatform("win32");
	answers.run = (_command, args) =>
		args.at(-1)?.includes("=") ? null : "15\r\n";
	const { result, warnings } = await recordWarnings(() =>
		cpuAffinity.pinDriver(1234, 4),
	);
	expect(result).toBeNull();
	expect(warnings).toEqual([]);
});

it.runIf(platform === "linux")(
	"a pin taskset cannot apply is a failure",
	async () => {
		const cores = cpuAffinity.hostCores() ?? [];
		expect(cores.length).toBeGreaterThan(1);
		answers.run = (_command, args) => (args[0] === "-V" ? "taskset" : null);
		await expectFailure(process.pid, 1, /taskset could not change/);
		expect(cpuAffinity.hostCores()).toEqual(cores);
	},
);

it("a Windows mask that cannot be read is a failure", async () => {
	onPlatform("win32");
	answers.run = () => null;
	await expectFailure(1234, 2, /could not be read/);
});

it("a Windows mask that cannot be set is a failure", async () => {
	onPlatform("win32");
	answers.run = (_command, args) =>
		args.at(-1)?.includes("=") ? null : "15\r\n";
	await expectFailure(1234, 2, /refused the affinity mask/);
});
