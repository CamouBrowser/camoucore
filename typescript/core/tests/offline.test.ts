/**
 * Twin of python/core/tests/test_offline.py: with no network a launch does not
 * wait for one, and what needs the internet says so.
 */
import * as dns from "node:dns";
import * as net from "node:net";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NoResponse, request } from "../src/download.js";
import { InvalidIP } from "../src/exceptions.js";
import { PROXIED_LOOKUP_LIMIT_MS, proxyExitGeo, publicIP } from "../src/ip.js";
import { FIREFOX, Product } from "../src/product.js";
import { SEND_TIMEOUT_MS, Telemetry } from "../src/telemetry.js";

const realSetTimeout = setTimeout;

afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

describe("a telemetry report", () => {
	const PRODUCT = new Product("camoutest", "Camoutest", FIREFOX);

	function reporter(): Telemetry {
		const launch = new Telemetry(PRODUCT, {
			version: "1",
			browserVersion: "1",
			crossOs: false,
			passthrough: false,
			proxy: null,
			intervalMs: 0,
		});
		launch.tally.observe(1, "shop.example", ["datadome", "block", false, true]);
		return launch;
	}

	it("is given up when no resolver answers, before fetch() asks one it cannot stop asking", async () => {
		const fetched = vi.fn();
		vi.stubGlobal("fetch", fetched);
		let cancelled: (error: Error) => void = () => {};
		vi.spyOn(dns.promises.Resolver.prototype, "resolve4").mockImplementation(
			(() =>
				new Promise((_, reject) => {
					cancelled = reject;
				})) as never,
		);
		vi.spyOn(dns.promises.Resolver.prototype, "cancel").mockImplementation(() =>
			cancelled(Object.assign(new Error("cancelled"), { code: dns.CANCELLED })),
		);
		const started = Date.now();
		await reporter().close();
		expect(Date.now() - started).toBeLessThan(SEND_TIMEOUT_MS + 1000);
		expect(fetched).not.toHaveBeenCalled();
	});

	it.each([
		["the resolver answers", async () => ["192.0.2.1"]],
		[
			"the resolver knows no such name, which /etc/hosts may",
			async () => {
				throw Object.assign(new Error("no"), { code: dns.NOTFOUND });
			},
		],
	])("is sent when %s", async (_, answer) => {
		const fetched = vi.fn(async () => new Response());
		vi.stubGlobal("fetch", fetched);
		vi.spyOn(dns.promises.Resolver.prototype, "resolve4").mockImplementation(
			answer as never,
		);
		await reporter().close();
		expect(fetched).toHaveBeenCalledTimes(1);
	});
});

describe("a lookup through a proxy that never answers", () => {
	let server: net.Server;
	let connections = 0;
	let open = new Set<net.Socket>();
	const turn = () => new Promise((resolve) => realSetTimeout(resolve, 20));

	beforeEach(async () => {
		connections = 0;
		open = new Set();
		server = net.createServer((socket) => {
			connections++;
			open.add(socket);
			socket.on("close", () => open.delete(socket));
			socket.on("error", () => {});
			socket.resume();
		});
		await new Promise<void>((resolve) =>
			server.listen(0, "127.0.0.1", resolve),
		);
		vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
	});

	afterEach(() => {
		for (const socket of open) socket.destroy();
		server.close();
	});

	/** How `lookup` fails, with a second passing for each turn its sockets get. */
	async function outlast(lookup: Promise<unknown>): Promise<Error> {
		let error: Error | undefined;
		lookup.catch((e) => {
			error = e;
		});
		while (!error) {
			await turn();
			await vi.advanceTimersByTimeAsync(1000);
		}
		await turn();
		return error;
	}

	it("gives up as a whole, and leaves no connection open", async () => {
		const { port } = server.address() as net.AddressInfo;
		const started = Date.now();
		const error = await outlast(publicIP(`http://127.0.0.1:${port}`));
		expect(error).toBeInstanceOf(InvalidIP);
		expect(error.message).toContain("needs the internet");
		expect(Date.now() - started).toBeLessThanOrEqual(
			PROXIED_LOOKUP_LIMIT_MS + 1000,
		);
		expect(connections).toBe(2);
		expect(open.size).toBe(0);
	});

	it("fails for the exit's place too, with nothing left open", async () => {
		const { port } = server.address() as net.AddressInfo;
		const error = await outlast(proxyExitGeo(`socks5://127.0.0.1:${port}`));
		expect(error).toBeInstanceOf(InvalidIP);
		expect(open.size).toBe(0);
	});
});

describe("a download", () => {
	const failing = (code: string) =>
		vi.fn().mockRejectedValue(
			Object.assign(new TypeError("fetch failed"), {
				cause: { code, message: code },
			}),
		);

	it.each([
		"EAI_AGAIN",
		"ENETUNREACH",
	])("is not tried again with no network (%s)", async (code) => {
		const fetched = failing(code);
		vi.stubGlobal("fetch", fetched);
		await expect(request("https://files.example/a.zip", {})).rejects.toThrow(
			NoResponse,
		);
		expect(fetched).toHaveBeenCalledTimes(1);
	});

	it("names what it was when it ran out of time", async () => {
		vi.stubGlobal(
			"fetch",
			(_: string, init: RequestInit) =>
				new Promise((_, reject) => {
					init.signal?.addEventListener("abort", () =>
						reject(init.signal?.reason),
					);
				}),
		);
		await expect(
			request("https://files.example/a.zip", {
				signal: AbortSignal.timeout(50),
			}),
		).rejects.toThrow("Could not download https://files.example/a.zip");
	});
});
