import { randomBytes } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { afterEach, expect, it } from "vitest";
import { type Capture, LiveView } from "../../src/mcp/live-view.js";
import { events } from "./events.js";

let view: LiveView | undefined;
afterEach(() => view?.close());

/** Too large for the connection's buffers, zipped too: it leaves the viewer behind. */
const large = () => ({ jpeg: randomBytes(6_000_000) });

async function watch(capture: Capture) {
	view = await LiveView.start("Camoutest");
	view.watch("a", { start: () => capture, pointer: () => null });
	return events(`${view.url("a")}/events`);
}

it("sends a viewer that was behind the last frame of a page that then stays still", async () => {
	const looks = [large(), large(), large()];
	const last = looks[2]?.jpeg.toString("base64");
	const stream = await watch(async () => ({ frame: looks.shift() }));
	await expect.poll(() => looks.length, { timeout: 5000 }).toBe(0);
	await sleep(300);
	await stream.until(({ data }) => data === last, 5000);
	stream.close();
}, 15_000);

it("sends a viewer that was behind no frame from before the page was hidden", async () => {
	const looks = [
		large(),
		{ jpeg: Buffer.from("typed") },
		{ hidden: "holds a secret" },
	];
	const stream = await watch(async () => ({ frame: looks.shift() }));
	await expect.poll(() => looks.length, { timeout: 5000 }).toBe(0);
	await sleep(300);
	const seen: string[] = [];
	await stream.until(({ event, data }) => {
		seen.push(data);
		return event === "hidden";
	}, 5000);
	expect(seen).not.toContain(Buffer.from("typed").toString("base64"));
	await expect(stream.next(500)).rejects.toThrow("no event");
	stream.close();
}, 15_000);

it("looks again within seconds of a slow look", async () => {
	const looks: number[] = [];
	const stream = await watch(async () => {
		looks.push(Date.now());
		if (looks.length === 1) await sleep(1500);
		return {};
	});
	await expect.poll(() => looks.length, { timeout: 8000 }).toBeGreaterThan(1);
	expect((looks[1] as number) - (looks[0] as number)).toBeLessThan(4000);
	stream.close();
}, 15_000);
