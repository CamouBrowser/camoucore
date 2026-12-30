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
	/** The page's text, as Playwright's hasText searches it. */
	text: "Go",
	/** A placeholder and an image's alt text the page shows. */
	placeholder: "Your name",
	alt: "A cat",
	/** What the page's text fields hold, password fields aside. */
	fields: [],
	/** What a screenshot of the page returns. */
	image: Buffer.from("not really a png"),
	/**
	 * What happens to the page while a screenshot is taken, given a function
	 * that navigates its main frame as the browser would. The screenshot waits
	 * for what it returns.
	 */
	duringScreenshot: undefined,
	/** What happens while the page's fields are read; the read waits for what it returns. */
	duringRead: undefined,
	/** How long a search of the page's text takes, in ms. */
	textDelay: 0,
	/**
	 * A URL the main frame has committed to before its listeners have heard,
	 * as a navigation off the allowed domains is until framenavigated.
	 */
	unannounced: undefined,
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
	 * Whether the next click or key closes its own tab: "during" it, so that it
	 * rejects as Playwright's does, or "after" it returned.
	 */
	pressCloses: undefined,
	/**
	 * The page's other frames: each with its URL, its box on the page (or none
	 * for one that is not laid out), and the text it draws, in no field.
	 */
	childFrames: [],
	/** Where humanize last put the pointer, in CSS px of the viewport. */
	cursor: undefined,
	/**
	 * How long each key of a key-by-key entry takes, in ms, the field and the
	 * pixels showing each as it goes in (a password field as a dot); at 0 the
	 * text goes in at once.
	 */
	keyMs: 0,
	// Whether a click turns the password field to text, as some pages do on focus.
	unmasks: false,
	unmasked: false,
	/** The URLs of the tabs a profile opens with. */
	restored: ["about:blank"],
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

function fakePage(url = "about:blank", context) {
	let pending;
	const listeners = {};
	const passwordField = {
		inputValue: async () => page.login.pass,
		fill: async (value) => {
			note({ action: "fill", selector: "password field", argument: value });
			page.login.pass = value;
		},
		// A sign-in that asks for the password on its next page hides the field.
		isVisible: async () => !page.login.passwordHidden,
		click: async () => note({ action: "click", selector: "password field" }),
		pressSequentially: async (value) => {
			note({
				action: "pressSequentially",
				selector: "password field",
				argument: value,
			});
			page.login.pass += value;
		},
		press: async (key) =>
			note({ action: "press", selector: "password field", argument: key }),
	};
	const fieldsFor = (selector) => {
		note({ action: "frameLocator", css: selector });
		if (selector === "input[type=password]") {
			if (!page.login) return [];
			// `newPass` is a second password field, as a form that changes one has.
			const { newPass } = page.login;
			return newPass === undefined
				? [passwordField]
				: [passwordField, { inputValue: async () => newPass }];
		}
		if (selector === "input:not([type=password]), textarea") {
			return page.fields.map((value) => ({ inputValue: async () => value }));
		}
		throw new Error(`the fake page has nothing for ${selector}`);
	};
	/** A query that finds what `finds` finds, and with or() what another does too. */
	const query = (finds) => ({
		count: async () => ((await finds()) ? 1 : 0),
		or: (other) =>
			query(async () => (await finds()) || (await other.count()) > 0),
	});
	const mainFrame = {
		url: () => page.unannounced ?? url,
		locator: (selector, options) => ({
			all: async () => fieldsFor(selector),
			elementHandles: async () => {
				await page.duringRead?.();
				return fieldsFor(selector).map((field) => ({
					...field,
					dispose: async () => {},
				}));
			},
			// The page's text, searched as Playwright's hasText searches it.
			...query(async () => {
				if (selector !== ":root" || !options?.hasText) {
					throw new Error(`the fake page cannot count ${selector}`);
				}
				note({ action: "textSearch", pattern: String(options.hasText) });
				await new Promise((resolve) => setTimeout(resolve, page.textDelay));
				return options.hasText.test(page.text);
			}),
		}),
		getByPlaceholder: (pattern) =>
			query(async () => pattern.test(page.placeholder)),
		getByAltText: (pattern) => query(async () => pattern.test(page.alt)),
		// No element is found by role here, so every action keeps its aria ref.
		getByRole: () => ({ count: async () => 0 }),
	};
	const navigate = (target) => {
		url = target;
		for (const listener of listeners.framenavigated ?? []) listener(mainFrame);
	};
	/** The navigation the browser has begun, until it commits or ends. */
	let navigating;
	const startNavigation = ({ to, fails, after = 20 }) => {
		navigating = new Promise((resolve) =>
			setTimeout(() => {
				navigating = undefined;
				if (!fails) navigate(to);
				resolve();
			}, after),
		);
	};
	/** A click, by ref or at a point, which starts page.clickNavigates. */
	const clicked = () => {
		const navigation = page.clickNavigates;
		if (navigation) setTimeout(() => startNavigation(navigation), 10);
	};
	let closed = false;
	/** A press by `call`, which closes the tab when page.pressCloses says so. */
	const pressed = (call) => {
		const when = page.pressCloses;
		page.pressCloses = undefined;
		if (!when) return;
		const close = () => {
			closed = true;
			for (const listener of listeners.close ?? []) listener();
		};
		if (when === "after") return void setTimeout(close, 10);
		close();
		throw new Error(`${call}: Target page, context or browser has been closed`);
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
				name === "type" && selector === "aria-ref=pass" && !page.unmasked
					? "password"
					: null,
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
				if (selector === "aria-ref=pass") page.unmasked = page.unmasks;
				clicked();
				pressed("mouse.up");
			},
			hover: act("hover"),
			pressSequentially: async (text) => {
				await act("pressSequentially")(text);
				if (page.login && field[selector]) page.login[field[selector]] += text;
				for (let typed = 1; page.keyMs && typed <= text.length; typed++) {
					const part = text.slice(0, typed);
					if (page.login && field[selector] && !page.unmasked)
						page.login[field[selector]] = part;
					else page.fields = [part];
					page.image = Buffer.from(`${typed} keys in`);
					await new Promise((resolve) => setTimeout(resolve, page.keyMs));
				}
			},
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
	const opened = {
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
		url: () => page.unannounced ?? url,
		isClosed: () => closed,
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
		screenshot: async (options) => {
			note({ action: "screenshot", options });
			await page.duringScreenshot?.(navigate);
			return page.image;
		},
		// The only thing the server evaluates on a page: the viewport's size.
		evaluate: async () => ({ width: 1280, height: 720 }),
		mouse: {
			wheel: async (x, y) => note({ action: "wheel", x, y }),
			// Humanize moves the pointer to the point before it presses.
			click: async (x, y) => {
				note({ action: "mouseClick", x, y });
				page.cursor = { x, y };
				clicked();
				pressed("mouse.up");
			},
		},
		keyboard: {
			press: async (key) => {
				note({ action: "key", key });
				pressed("keyboard.press");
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
		// Where humanize's attach keeps the page's myuri actions.
		get [Symbol.for("camoucore.humanize-actions")]() {
			return page.cursor && { cursor: page.cursor };
		},
		mainFrame: () => mainFrame,
		context: () => context?.() ?? { pages: () => [opened], on: () => {} },
		frames: () => [
			mainFrame,
			...page.childFrames.map((child) => ({
				url: () => child.url,
				locator: (_selector, options) => ({
					elementHandles: async () => [],
					...query(async () => options?.hasText?.test(child.text ?? "")),
				}),
				getByPlaceholder: () => query(async () => false),
				getByAltText: () => query(async () => false),
				frameElement: async () => ({
					boundingBox: async () => child.box,
					dispose: async () => {},
				}),
			})),
		],
	};
	return opened;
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
	// with its tabs, and it ends with "close" rather than "disconnected".
	if (options.persistent_context) {
		const pages = page.restored.map((url) => fakePage(url, () => context));
		const context = {
			pages: () => pages,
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
		return context;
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
