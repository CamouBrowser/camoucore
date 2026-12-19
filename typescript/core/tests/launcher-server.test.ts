/**
 * The launcher server (core/src/launcher/server.ts), with the launcher's own
 * modules faked. With headless: "virtual-gpu" it proves the GPU through its
 * own server; whatever fails after the server is up must close it and kill
 * the display (python/core/src/launcher/server.py shuts the process down on
 * any error).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
	launchServer: vi.fn(),
	connect: vi.fn(),
}));

vi.mock("playwright-core", () => ({
	firefox: {
		name: "firefox",
		launchServer: mocks.launchServer,
		connect: mocks.connect,
	},
	chromium: {
		name: "chromium",
		launchServer: mocks.launchServer,
		connect: mocks.connect,
	},
}));
vi.mock("../src/cpu_affinity.js", () => ({
	withUnpinnedLaunch: <T>(fn: () => T) => fn(),
}));

const { Server, browserType } = await import("../src/launcher/server.js");
const { ValueError } = await import("../src/exceptions.js");
const { CHROMIUM, FIREFOX, Product } = await import("../src/product.js");

class GpuDisplay {
	kill = vi.fn();
}

const PRODUCTS = [
	new Product("camoutestfox", "Camoutestfox", FIREFOX),
	new Product("camoutestwolf", "Camoutestwolf", CHROMIUM),
];

let server: {
	on: ReturnType<typeof vi.fn>;
	close: ReturnType<typeof vi.fn>;
	kill: ReturnType<typeof vi.fn>;
	wsEndpoint: ReturnType<typeof vi.fn>;
};
let browser: { close: ReturnType<typeof vi.fn> };
let display: GpuDisplay;
let proveGpu: ReturnType<typeof vi.fn>;

function serve(product: InstanceType<typeof Product>, hooks = {}) {
	return new Server<Record<string, any>>(product, {
		launchOptions: async () => ({ some_option: 1 }),
		startVirtualDisplay: async () => [display as any, false],
		drivenChannels: () => [],
		GpuDisplay: GpuDisplay as any,
		proveGpu: proveGpu as any,
		...hooks,
	});
}

beforeEach(() => {
	display = new GpuDisplay();
	server = {
		on: vi.fn(),
		close: vi.fn(async () => {}),
		kill: vi.fn(async () => {}),
		wsEndpoint: vi.fn(() => "ws://127.0.0.1:1/x"),
	};
	browser = { close: vi.fn(async () => {}) };
	mocks.launchServer.mockReset().mockResolvedValue(server);
	mocks.connect.mockReset().mockResolvedValue(browser);
	proveGpu = vi.fn().mockResolvedValue(undefined);
});

describe.each(PRODUCTS)("$name", (product) => {
	it("serves the launcher's engine, with its options camelCased", async () => {
		await expect(serve(product).launchServer({})).resolves.toBe(server);
		expect(browserType(product.engine)).toMatchObject({
			name: product.engine.name,
		});
		expect(mocks.launchServer).toHaveBeenCalledWith({ someOption: 1 });
	});

	it.each([
		"persistent_context",
		"user_data_dir",
	])("refuses %s in the launcher's words", async (option) => {
		const error = await serve(product)
			.launchServer({ [option]: "/tmp/profile" })
			.catch((e) => e);
		expect(error).toBeInstanceOf(ValueError);
		expect(error.message).toBe(
			`launch_server() does not support '${option}': Playwright cannot serve a persistent ` +
				"context over a websocket endpoint. Use " +
				`${product.title}(persistent_context=True, ...) in-process instead.`,
		);
	});

	it("close() resolves only once what the server held is released", async () => {
		// As Playwright's BrowserServer does: "close" fires, then close() resolves,
		// and neither waits for a listener's promise. A host that exits as soon as
		// close() resolves must not lose the release.
		const listeners: Array<() => void> = [];
		server.on = vi.fn((event: string, listener: () => void) => {
			if (event === "close") listeners.push(listener);
		});
		server.close = vi.fn(async () => {
			for (const listener of listeners) listener();
		});
		let released = false;
		const release = vi.fn(async () => {
			await new Promise((resolve) => setTimeout(resolve, 20));
			released = true;
		});
		const served = await serve(product, {
			startVirtualDisplay: async () => [null, true],
			claim: async () => ({ release }),
		}).launchServer({});
		expect(release).not.toHaveBeenCalled();
		await served.close();
		expect(released).toBe(true);
	});

	it("kill() resolves only once what the server held is released, even when the kill fails", async () => {
		const failure = new Error("no such process");
		server.kill = vi.fn(async () => {
			throw failure;
		});
		let released = false;
		const release = vi.fn(async () => {
			await new Promise((resolve) => setTimeout(resolve, 20));
			released = true;
		});
		const served = await serve(product, {
			startVirtualDisplay: async () => [null, true],
			claim: async () => ({ release }),
		}).launchServer({});
		await expect(served.kill()).rejects.toBe(failure);
		expect(released).toBe(true);
	});

	it("releases what the server held when its browser goes away by itself", async () => {
		const listeners: Array<() => void> = [];
		server.on = vi.fn((event: string, listener: () => void) => {
			if (event === "close") listeners.push(listener);
		});
		const release = vi.fn(async () => {});
		await serve(product, {
			startVirtualDisplay: async () => [null, true],
			claim: async () => ({ release }),
		}).launchServer({});
		for (const listener of listeners) listener();
		expect(release).toHaveBeenCalled();
	});

	it("returns the server and leaves it running when the GPU proof passes", async () => {
		await expect(
			serve(product).launchServer({ headless: "virtual-gpu" }),
		).resolves.toBe(server);
		expect(server.close).not.toHaveBeenCalled();
		expect(display.kill).not.toHaveBeenCalled();
		expect(browser.close).toHaveBeenCalledOnce();
	});

	it("closes the server and kills the display when the connect fails", async () => {
		const failure = new Error("connect refused");
		mocks.connect.mockRejectedValue(failure);
		await expect(
			serve(product).launchServer({ headless: "virtual-gpu" }),
		).rejects.toBe(failure);
		expect(server.close).toHaveBeenCalledOnce();
		expect(display.kill).toHaveBeenCalledOnce();
	});

	it("closes the server and kills the display when the proof fails", async () => {
		const failure = new Error("software renderer");
		proveGpu.mockRejectedValue(failure);
		await expect(
			serve(product).launchServer({ headless: "virtual-gpu" }),
		).rejects.toBe(failure);
		expect(server.close).toHaveBeenCalledOnce();
		expect(display.kill).toHaveBeenCalledOnce();
		expect(browser.close).toHaveBeenCalledOnce();
	});
});
