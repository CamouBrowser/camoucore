// The npm twin of offline.py: launch an installed npm driver with no network.
// Run by offline.sh, from the directory camoucore is installed in.
import assert from "node:assert";
import http from "node:http";
import net from "node:net";

const LIMITS_S = { launch: 20, page: 10, close: 3, "proxy lookup": 25 };
const [launcher, network] = process.argv.slice(2);

const failed = await new Promise((resolve) => {
	const socket = net.connect({ host: "1.1.1.1", port: 443, timeout: 2000 });
	const done = (what) => {
		socket.destroy();
		resolve(what);
	};
	socket.on("connect", () => done("on"));
	socket.on("timeout", () => {
		console.log("the network is off: timed out");
		done("silent");
	});
	socket.on("error", (error) => {
		console.log(`the network is off: ${error.message}`);
		done("none");
	});
});
assert.equal(failed, network, `::error::the network is ${failed}`);

const api = await import(`camoucore/${launcher}`);
const server = http.createServer((_, response) => {
	response.writeHead(200, {
		"Content-Type": "text/html",
		"cf-ray": "1",
		"cf-mitigated": "challenge",
	});
	response.end("<title>offline</title>");
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const told = [];
process.on("warning", (warning) => told.push(String(warning.message)));

const took = {};
let started = performance.now();
const lap = (name) => {
	const now = performance.now();
	took[name] = Math.round((now - started) / 100) / 10;
	started = now;
};
const open = api[launcher[0].toUpperCase() + launcher.slice(1)];
const browser = await open({ headless: true });
lap("launch");
const page = await browser.newPage();
await page.goto(`http://127.0.0.1:${server.address().port}/`);
assert.equal(await page.title(), "offline");
lap("page");
await assert.rejects(
	api.NewContext(browser, { proxy: { server: "http://192.0.2.1:3128" } }),
	{ name: "InvalidIP" },
);
lap("proxy lookup");
await browser.close();
lap("close");
server.closeAllConnections();
server.close();
console.log(took);
assert.deepEqual(
	told.filter((message) => /telemetry|download/i.test(message)),
	[],
);
for (const [name, seconds] of Object.entries(took))
	assert.ok(seconds <= LIMITS_S[name], `waited on the network: ${name}`);
console.log(Math.floor(Date.now() / 1000));
