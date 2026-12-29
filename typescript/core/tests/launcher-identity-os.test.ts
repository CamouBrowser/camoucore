/** Twin of python/core/tests/test_identity_os.py. */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { describe, expect, it } from "vitest";
import { UnsupportedOSSpoof } from "../src/exceptions.js";
import {
	isProBuild,
	proRenders,
	standardIdentityOs,
} from "../src/launcher/identity_os.js";
import { recordWarnings } from "../src/warnings.js";

const text = (key: string, values: Record<string, unknown> = {}) =>
	`${key} ${values.identity ?? ""} on ${values.host} set accept=True`;

async function choose(
	asked: string | string[] | undefined,
	host: string | undefined,
	accepted = false,
	wasAsked = true,
) {
	const { result, error, warnings } = await recordWarnings(() =>
		standardIdentityOs(asked, host, text, accepted, wasAsked),
	);
	if (error) throw error;
	return [result, warnings.map((w) => w.message.split("\n")[0].trim())];
}

describe("the OS a standard launch claims", () => {
	it("is this machine's when nothing is asked, without a word", async () => {
		for (const host of ["linux", "windows", "macos"])
			for (const accepted of [false, true]) {
				expect(await choose(undefined, host, accepted, false)).toEqual([
					host,
					[],
				]);
				expect(await choose(host, host, accepted)).toEqual([host, []]);
			}
	});

	it("is refused when it is another, as Pro only where Pro renders it", async () => {
		await expect(choose("windows", "linux")).rejects.toThrow(
			"cross_os_pro Windows on Linux",
		);
		for (const [asked, host] of [
			["macos", "linux"],
			["linux", "windows"],
			["windows", "macos"],
		])
			await expect(choose(asked, host)).rejects.toThrow("cross_os_unsupported");
		await expect(choose(["windows", "macos"], "linux")).rejects.toThrow(
			UnsupportedOSSpoof,
		);
		await expect(choose("macos", "linux", false, false)).rejects.toThrow(
			UnsupportedOSSpoof,
		);
	});

	it("names the ones Pro renders, and the option as JavaScript writes it", async () => {
		await expect(choose(["windows", "macos"], "linux")).rejects.toThrow(
			"cross_os_pro Windows on Linux set accept: true",
		);
	});

	it("is the one asked for once accepted", async () => {
		expect(await choose("windows", "linux", true)).toEqual(["windows", []]);
		expect(await choose(["windows", "linux"], "linux", true)).toEqual([
			["windows", "linux"],
			[],
		]);
	});

	it("narrows a list that names this machine's, saying so if it was asked", async () => {
		expect(await choose(["windows", "linux"], "linux")).toEqual([
			"linux",
			["cross_os_narrowed  on Linux set accept: true"],
		]);
		expect(await choose(["windows", "linux"], "linux", false, false)).toEqual([
			"linux",
			[],
		]);
	});

	it("is left alone on a host no browser runs on", async () => {
		expect(await choose("windows", undefined)).toEqual(["windows", []]);
	});
});

it("a Pro build is known by its file", () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "identity-os-"));
	try {
		expect(isProBuild(path.join(dir, "browser"))).toBe(false);
		fs.writeFileSync(path.join(dir, "pro-build.json"), "{}");
		expect(isProBuild(path.join(dir, "browser"))).toBe(true);
	} finally {
		fs.rmSync(dir, { recursive: true, force: true });
	}
	expect(proRenders("linux")).toEqual(["linux", "windows"]);
	expect(proRenders("macos")).toEqual(["macos"]);
});
