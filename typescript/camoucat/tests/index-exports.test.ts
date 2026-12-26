/**
 * What the MCP server needs of a launcher (core/src/mcp/server.ts, Launcher):
 * PRODUCT and NewBrowser from the launcher's entry point.
 */
import { describe, expect, it } from "vitest";

import * as camoucat from "../src/index.js";

describe("the package entry point", () => {
	it("exports what the MCP server drives a launcher through", () => {
		expect(camoucat.PRODUCT.name).toBe("camoucat");
		expect(typeof camoucat.NewBrowser).toBe("function");
	});

	it("exports Camoucat Pro's errors, options and proxy listings", () => {
		expect(camoucat.WAITLIST).toBe(
			"We will be launching soon! Please join the waitlist here: camoubrowser.com",
		);
		expect(new camoucat.ProNotLaunched("profile")).toBeInstanceOf(Error);
		expect(new camoucat.LeaseRefused("x")).toBeInstanceOf(camoucat.ProError);
		for (const listing of [
			camoucat.listProxies,
			camoucat.listStatics,
			camoucat.proxyTargets,
			camoucat.releaseStatic,
		]) {
			expect(typeof listing).toBe("function");
		}
		expect(camoucat.ProxyType).toBeDefined();
	});
});
