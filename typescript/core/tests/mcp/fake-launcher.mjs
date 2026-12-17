/**
 * A launcher with no browser behind it, for driving the server over the
 * protocol. Everything the page is asked goes to `calls` and, when
 * FAKE_LAUNCHER_LOG is set, to that file, since a spawned server's calls are
 * in another process.
 */
import fs from "node:fs";

export const calls = [];

/**
 * What the fake page shows: its accessibility tree, and whether an element a
 * file is uploaded to is the file input itself rather than a picker button.
 */
export const page = {
	tree: '- button "Go" [ref=e2]',
	fileInput: true,
	/**
	 * A URL the main frame commits to while the next snapshot is read, which
	 * then fails as Playwright's does when a frame detaches under it.
	 */
	navigatesDuringSnapshot: undefined,
	/**
	 * As a real browser: framenavigated reaches listeners a moment after the
	 * URL changes, and a goto takes a moment, failing when another starts.
	 */
	slowNavigation: false,
	/** The page's title, which a test can have echo a field. */
	title: "A page",
	/**
	 * A login form: the username field is ref `user`, the password field ref
	 * `pass`, and the browser's dropdown fills `saved[n - 1]` on Enter after
	 * n ArrowDowns, as Firefox's does with its rows in order.
	 */
	login: undefined,
	/**
	 * The navigation a click starts, as a link's: the browser begins it a
	 * moment after the click returns, and `after` ms later (20 by default) it
	 * commits to `to`, or, with `fails`, ends without a page.
	 */
	clickNavigates: undefined,
	/**
	 * The page's other frames: each with its URL and its box on the page, or
	 * none for one that is not laid out.
	 */
	childFrames: [],
};

/** A login form with these saved logins and nothing typed. */
export function loginForm(saved = []) {
	// The page focused the username field itself, as many login pages do.
	return {
		user: "",
		pass: "",
		saved,
		downs: 0,
		open: false,
		focused: "aria-ref=user",
	};
}

function note(entry) {
	calls.push(entry);
	if (process.env.FAKE_LAUNCHER_LOG)
		fs.appendFileSync(
			process.env.FAKE_LAUNCHER_LOG,
			`${JSON.stringify(entry)}\n`,
		);
}

// Real launchers print on import and on launch; the server must keep it off
// the protocol.
console.log("launcher chatter on import");

export const PRODUCT = {
	name: "camoutest",
	title: "Camoutest",
	engine: { name: "firefox" },
};

function fakePage() {
	let url = "about:blank";
	let pending;
	const listeners = {};
	const passwordField = {
		inputValue: async () => page.login.pass,
		fill: async (value) => {
			note({ action: "fill", selector: "password field", argument: value });
			page.login.pass = value;
		},
	};
	const mainFrame = {
		url: () => url,
		locator: () => ({
			all: async () => (page.login ? [passwordField] : []),
		}),
		// No element is found by role here, so every action keeps its aria ref.
		getByRole: () => ({ count: async () => 0 }),
	};
	const emit = (event, value) => {
		for (const listener of listeners[event] ?? []) listener(value);
	};
	/** The navigation the browser has begun, until it commits or ends. */
	let navigating;
	const startNavigation = ({ to, fails, after = 20 }) => {
		navigating = new Promise((resolve) =>
			setTimeout(() => {
				navigating = undefined;
				if (!fails) {
					url = to;
					emit("framenavigated", mainFrame);
				}
				resolve();
			}, after),
		);
	};
	const field = { "aria-ref=user": "user", "aria-ref=pass": "pass" };
	const locator = (selector) => {
		const act = (action) => async (argument) => {
			if (selector === "aria-ref=gone")
				throw new Error("Element is not attached: stale ref");
			note({ action, selector, argument });
		};
		return {
			// As Playwright's: nothing looks at the page while a navigation is
			// under way, and the wait gives up at its timeout.
			waitFor: async ({ timeout }) => {
				let timer;
				const late = new Promise((_, reject) => {
					timer = setTimeout(
						() =>
							reject(
								new Error(`locator.waitFor: Timeout ${timeout}ms exceeded.`),
							),
						timeout,
					);
				});
				await Promise.race([navigating, late]).finally(() =>
					clearTimeout(timer),
				);
			},
			// "missing" is a ref the page no longer holds; "gone" one it loses mid-action.
			count: async () => (selector === "aria-ref=missing" ? 0 : 1),
			fill: async (value) => {
				await act("fill")(value);
				if (page.login && field[selector]) page.login[field[selector]] = value;
			},
			inputValue: async () => page.login?.[field[selector]] ?? "",
			getAttribute: async (name) =>
				name === "type" && selector === "aria-ref=pass" ? "password" : null,
			elementHandle: async () => ({
				ownerFrame: async () => mainFrame,
				dispose: async () => {},
			}),
			blur: async () => {
				await act("blur")();
				if (page.login?.focused === selector) page.login.focused = undefined;
			},
			focus: async () => {
				await act("focus")();
				const login = page.login;
				// As Firefox: its login dropdown opens when the field gains focus,
				// not when the field that has it is focused again.
				if (login && field[selector] && login.focused !== selector) {
					login.focused = selector;
					login.open = true;
				}
			},
			click: async (argument) => {
				await act("click")(argument);
				const navigation = page.clickNavigates;
				if (navigation) setTimeout(() => startNavigation(navigation), 10);
			},
			hover: act("hover"),
			pressSequentially: act("pressSequentially"),
			press: act("press"),
			scrollIntoViewIfNeeded: act("scrollIntoViewIfNeeded"),
			ariaSnapshot: async (options) => {
				note({ action: "ariaSnapshot", selector, options });
				return page.tree;
			},
			evaluate: async () => page.fileInput,
			setInputFiles: act("setInputFiles"),
			selectOption: async (values) => {
				note({ action: "selectOption", selector, argument: values });
				return values;
			},
		};
	};
	return {
		goto: async (target) => {
			note({ action: "goto", url: target });
			if (page.slowNavigation) {
				const mine = { target };
				pending = mine;
				await new Promise((resolve) => setTimeout(resolve, 20));
				if (pending !== mine)
					throw new Error(
						`page.goto: Navigation to "${target}" is interrupted by another navigation to "${pending.target}"`,
					);
				pending = undefined;
			}
			url = target;
			return { status: () => 200 };
		},
		url: () => url,
		title: async () => page.title,
		ariaSnapshot: async (options) => {
			note({ action: "ariaSnapshot", options });
			const target = page.navigatesDuringSnapshot;
			if (target) {
				page.navigatesDuringSnapshot = undefined;
				url = target;
				const navigated = () => {
					for (const listener of listeners.framenavigated ?? [])
						listener(mainFrame);
				};
				if (page.slowNavigation) setTimeout(navigated, 5);
				else navigated();
				throw new Error("locator.all: Frame was detached");
			}
			return page.tree;
		},
		waitForEvent: async (event) => ({
			setFiles: async (files) =>
				note({ action: "chooserSetFiles", event, files }),
		}),
		locator,
		bringToFront: async () => note({ action: "bringToFront" }),
		screenshot: async () => Buffer.from("not really a png"),
		mouse: {
			wheel: async (x, y) => note({ action: "wheel", x, y }),
			click: async (x, y) => note({ action: "mouseClick", x, y }),
		},
		keyboard: {
			press: async (key) => {
				note({ action: "key", key });
				const login = page.login;
				if (!login) return;
				if (key === "ArrowDown") {
					// On a closed dropdown, ArrowDown only opens it.
					if (login.open) login.downs += 1;
					login.open = true;
				}
				if (key === "Enter") {
					const chosen = login.saved[login.downs - 1];
					login.open = false;
					if (chosen) {
						login.user = chosen.username;
						login.pass = chosen.password;
					}
					login.downs = 0;
				}
			},
		},
		waitForTimeout: async () => {},
		waitForLoadState: async (state) =>
			note({ action: "waitForLoadState", state }),
		goBack: async () => note({ action: "goBack" }),
		on: (event, listener) => {
			listeners[event] = [...(listeners[event] ?? []), listener];
		},
		off: (event, listener) => {
			listeners[event] = (listeners[event] ?? []).filter(
				(added) => added !== listener,
			);
		},
		mainFrame: () => mainFrame,
		context: () => ({ on: () => {} }),
		frames: () => [
			mainFrame,
			...page.childFrames.map((child) => ({
				url: () => child.url,
				locator: () => ({ all: async () => [] }),
				frameElement: async () => ({
					boundingBox: async () => child.box,
					dispose: async () => {},
				}),
			})),
		],
	};
}

export async function NewBrowser(browserType, options) {
	note({ action: "launch", engine: browserType.name?.(), options });
	process.stdout.write("launcher chatter on launch\n");
	const listeners = [];
	const end = () => {
		for (const listener of listeners) listener();
	};
	const close = async () => {
		note({ action: "close" });
		end();
	};
	// As Playwright does: a persistent launch is the profile's context, open
	// with one tab, and it ends with "close" rather than "disconnected".
	if (options.persistent_context) {
		const page = fakePage();
		return {
			pages: () => [page],
			newPage: async () => fakePage(),
			on: (event, listener) => {
				if (event === "close") listeners.push(listener);
			},
			close: async () => {
				note({ action: "close" });
				// Playwright says "close" before the browser has let go of its
				// profile; a removal then would race the browser's last writes.
				end();
				fs.writeFileSync(`${options.user_data_dir}/sessionstore.jsonlz4`, "");
			},
			crash: end,
		};
	}
	return {
		newPage: async () => fakePage(),
		on: (event, listener) => {
			if (event === "disconnected") listeners.push(listener);
		},
		close,
		/** Ends the browser the way a crash does, without close(). */
		crash: end,
	};
}
