<div align="center">

# camoucat (TypeScript)

#### The Node.js launcher for the Camoucat (formerly Camoufox) anti-detect browser.

</div>

`camoucat` drives the Camoucat browser through `playwright-core`. On every
launch it draws a complete device identity from BrowserForge's weekly
distribution, checks that the
parts agree with each other, and hands it to the browser, which spoofs it in
C++. With a proxy and `geoip: true` it also matches timezone, locale,
geolocation and the WebRTC IP to the proxy's exit IP.

It is a port of the Python package ([`python/`](https://github.com/daijro/camoucat/tree/main/python)) and does not call
Python. Both launchers read the same `properties.json`, write the same
`CAMOU_CONFIG`, share one browser install directory, and draw the same
identities: a pinned identity looks the same from either language. Notes for
AI coding agents are in [`AGENTS.md`](https://github.com/daijro/camoucat/blob/main/AGENTS.md#using-camoucat).

## Camoucat was Camoufox

Camoucat is Camoufox's new name. What used the old name still works, so
nothing has to change at once:

| Old name | New name | |
|---|---|---|
| `npm install camoufox` | `npm install camoucat` | The `camoufox` package depends on `camoucat` at the same version. Importing it or running its command warns once (a `DeprecationWarning`), naming `camoucat`. |
| `from "camoufox"`, `Camoufox`, `AsyncCamoufox` | `from "camoucat"`, `Camoucat`, `AsyncCamoucat` | The same exports. |
| the `camoufox` command | the `camoucat` command | The same CLI. |
| `CAMOUFOX_*` environment variables | `CAMOUCAT_*` | Both are read; when both are set, `CAMOUCAT_*` wins. Messages name the new one. |
| `~/.cache/camoufox` and `~/.config/camoufox` on Linux | `~/.cache/camoucat` and `~/.config/camoucat` | A folder under the old name keeps being used, so the browser is not downloaded again and your defaults file is still read. A new install, or a folder under the new name once it exists, uses the new one; for the browser's folder, the new name's counts once it holds an install, since the browser creates a cache folder under it on its first run. |
| Browser builds released as `camoufox-<version>-<build>-<os>.<arch>.zip`, holding `camoufox-bin`, `camoufox.exe` or `Camoufox.app` | `camoucat-<version>-<build>-<os>.<arch>.zip`, holding `camoucat-bin`, `camoucat.exe` or `Camoucat.app` | A build released under either name is found, installed and launched. |

The browser's repository and its release tags stay where they are,
[daijro/camoucat](https://github.com/daijro/camoucat).

## Install

```bash
npm install camoucat playwright-core
npx camoucat fetch
```

`camoucat` is the [daijro/camoucat](https://github.com/daijro/camoucat)
repository's package: a wrapper that re-exports this launcher,
`camoucore/camoucat` in the `camoucore` package, at the exact camoucore release
that browser was tested with, and pins that browser build
(`camoucat/camoucat_pin`), so you import from `camoucat`. camoucore on its own
fetches the browser camoucore's CI tested it with.

| Requirement | Value |
|---|---|
| Node.js | 20 or newer |
| `playwright-core` | peer dependency, below 1.63 |
| GeoIP | built in; the [GeoIP All-in-One](https://github.com/daijro/geoip-all-in-one) database downloads on first use and is refreshed once it is a week old (a failed refresh keeps the local copy, with a warning), into `~/.cache/camoucore/geoip` on Linux (camoucore's cache, shared by every launcher built on it) |

`camoucat fetch` installs the browser build this release is paired with.
Without it, the first launch downloads it.
It reads the build's release with one GitHub API call and exits non-zero
when it installs nothing. On a shared CI runner, set `GITHUB_TOKEN` to raise
GitHub's API rate limit.

## Usage

`Camoucat()` returns a Playwright `Browser` (or a `BrowserContext` for a
persistent profile), so existing Playwright code works once the launch is
changed.

```javascript
import { Camoucat } from "camoucat";

const browser = await Camoucat({ headless: true });
const page = await browser.newPage();
await page.goto("https://example.com");
await browser.close();
```

Playwright-Python has a sync and an async API, so the Python package has both.
`playwright-core` has one, so here every function returns a promise.
`AsyncCamoucat`, `AsyncNewBrowser` and `AsyncNewContext` are aliases kept for
parity with Python.

### Proxy with a matching location

```javascript
import { Camoucat } from "camoucat";

const browser = await Camoucat({
    proxy: { server: "http://proxy.example.com:8080", username: "user", password: "pass" },
    geoip: true,
});
```

`geoip: true` looks up the exit IP through the proxy, then sets timezone,
locale, geolocation and the WebRTC IP from it. Pass an IP string instead to
skip the lookup.

Without a proxy, sites can reach this machine over IPv6. IPv6 stays on when the
machine's IPv6 address geolocates where the IPv4 identity does. Otherwise, the
browser behaves as on an IPv4-only network, and a `LeakWarning` says why.

### Persistent profile

```javascript
import { Camoucat } from "camoucat";

const context = await Camoucat({ persistent_context: true, user_data_dir: "./profiles/alice" });
const page = await context.newPage();
await page.goto("https://example.com");
await context.close();
```

### Keep a login between runs

Playwright's `storageState` holds a context's cookies and `localStorage`. Save
it once logged in, and give it to a context of a later launch:

```javascript
import fs from "node:fs";
import { Camoucat, NewContext } from "camoucat";

const state = "alice.json";
const browser = await Camoucat({ headless: true });
const context = await NewContext(browser, {
    storageState: fs.existsSync(state) ? state : undefined,
});
const page = await context.newPage();
await page.goto("https://example.com");
// log in here if the page asks for it
await context.storageState({ path: state });
await browser.close();
```

`browser.newContext({ storageState })` takes it too, and so does a browser from
`connect()`: a [remote server](#remote-server) cannot serve a persistent
profile, but it can serve this. The file logs in whoever has it, so keep it as
you would a password. Each launch draws a new identity, and a site that ties a
session to its device may ask for the login again.

### One browser, many identities

`NewContext()` gives each context its own identity (navigator, screen, WebGL,
fonts, voices, timezone, WebRTC IP), applied through
`addInitScript` before any page script runs.

```javascript
import { Camoucat, NewContext } from "camoucat";

const browser = await Camoucat({ headless: true, canvas_noise: true });
const alice = await NewContext(browser);
const bob = await NewContext(browser, {
    proxy: { server: "http://proxy.example.com:8080", username: "user", password: "pass" },
});
await (await alice.newPage()).goto("https://example.com");
await (await bob.newPage()).goto("https://example.com");
await browser.close();
```

| `NewContext` option | Effect |
|---|---|
| `preset` | Use this fingerprint preset object instead of a BrowserForge draw. |
| `os` | `"windows"`, `"macos"` or `"linux"` for the drawn identity; by default the launch's. Another OS than this machine's throws `UnsupportedOSSpoof` on a standard browser, unless `i_know_what_im_doing: true` is passed here or at launch. On a browser without canvas noise, the host's OS, and anything else throws `ValueError`. |
| `ff_version` | Firefox major version claimed in the User-Agent. Defaults to the browser's own. |
| `webrtc_ip` | IPv4 or IPv6 address WebRTC reports. |
| `proxy` | Per-context proxy, in Playwright's format. The context is placed where the proxy exits: `webrtc_ip`, `timezoneId`, `locale` and `geolocation` each default to the exit IP's, looked up through the proxy unless all four are given, and `InvalidIP` is thrown if the lookup fails. The browser's own traffic (the push connection every context shares) belongs to no context: it takes the launch `proxy`, or without one the first proxied context's, for the browser's life. |
| `geolocation` | `{ latitude, longitude }`; also grants the `geolocation` permission. |
| `i_know_what_im_doing` | Accept the leaks of an identity on another OS. |
| anything else | Passed to Playwright's `browser.newContext()` (camelCase, e.g. `timezoneId`), overriding the generated value. |

A context's pages are the browser's window unless you pass `viewport`; a
viewport is handed to Playwright as given.

Canvas noise belongs to the browser, not the context (see
[The canvas on another OS](#the-canvas-on-another-os)). On a browser without it,
every context claims the host's OS and GPU too, since its canvas renders there.
Contexts on another OS also need `canvas_noise: true`.

Text rendering belongs to the browser and its host. The fonts an identity
claims are bundled, but line metrics, per-script fallback, codec answers and
system colours come from the host's platform code, so a launch or context
claiming another OS than the host's renders text as the host does. Claim the
host's OS where that matters.

The browser's own OS also decides some things for all its contexts. A browser
launched as Windows on a Linux or macOS host (`os: "windows"`, or drawn so)
computes `Math` as the Windows CRT does and uses Windows' keyboard shortcuts
(on a Linux host; on macOS only the editor caret style), middle-click and
scrollbars ([docs/HOST-PARITY.md](../docs/HOST-PARITY.md)).
Those are browser settings, so a macOS context on it has them too, and a
Windows context on a browser launched as another OS has the host's. `NewContext`
does not refuse the mix. Pass `os` at launch for the OS whose behaviour matters,
or use one browser per OS.

### Another OS than this machine's

A launch claims this machine's OS unless you name another. A standard build
renders text, graphics and maths as this machine does, so an identity on another
OS contradicts what a page measures: `os`, a `cpu`, a fingerprint, a preset or a
user agent that asks for one throws `UnsupportedOSSpoof`. A list that names this machine's OS
uses that one, with a `LeakWarning`.

- **Camoucat Pro** renders Windows on a Linux machine. No build renders macOS on
  another machine, or another OS on a Mac.
- **`i_know_what_im_doing: true`** launches it anyway, leaks included. It
  also silences the leak warnings that options print.

### The canvas on another OS

A page can draw a canvas or a WebGL scene and read the pixels back. Those pixels
come from the real OS, driver and GPU, whatever the identity claims.

- **On the host's OS, with no GPU named**, the identity claims no GPU: the
  launcher writes no WebGL vendor, renderer or parameters, and the browser
  reports its own, as stock Firefox on this machine does. They come from the
  same GL context as the pixels, so they agree by construction. Nothing is read
  first: no browser is started to ask the GPU. The CPU the page computes with
  is this machine's too, unless `cpu` names one, and WebGPU keeps the
  browser's own adapter. A machine that renders in software (no working GPU
  driver, as on most servers) reports its software renderer, such as `llvmpipe`
  on Linux. Contexts of such a browser claim the host's OS and no GPU.
- **On another OS, or with a GPU named** (`webgl_config`, a preset's GPU or a
  `webGl:*` config key; the host's own GPU is not read, so naming it counts),
  the pixels would show the real one. Camoucat then turns on the canvas
  protection of `privacy.resistFingerprinting`, and only that: canvas and WebGL
  readback return random data, as in LibreWolf, Tor Browser and Mullvad
  Browser. Stock Firefox does not do this, so the launch emits a
  `LeakWarning`; the browser reads as a privacy-hardened Firefox rather than a
  stock one.

`canvas_noise: true` turns the protection on for any OS (and draws a GPU),
`canvas_noise: false` never.

WebGPU: `navigator.gpu` exists only where Firefox on the claimed device has it
(Windows and Apple Silicon Macs). An identity that claims a GPU gets no
adapter: `requestAdapter()` returns `null`, as Firefox does for a blocked or
software GPU. A native identity keeps the browser's own WebGPU, untouched.

### Reading a page's own variables

`page.evaluate()` runs in an isolated world: it shares the page's DOM, but the
page cannot see it, and it cannot see the variables the page's scripts set.
`grecaptcha`, `turnstile`, `jQuery` and a site's own globals read as `undefined`
or raise "is not defined", on a page where they loaded and work. Some built-ins
read differently there too: a new iframe's `Intl` has no properties, and reading
an audio buffer raises an error about Xrays. A page's own scripts get neither.

To read what the page sees, launch with `main_world_eval: true` and start the
script with `mw:`:

```javascript
import { Camoucat } from "camoucat";

const browser = await Camoucat({ headless: true, main_world_eval: true });
const page = await browser.newPage();
await page.goto("https://www.google.com/recaptcha/api2/demo");
await page.evaluate("typeof grecaptcha"); // "undefined"
await page.evaluate("mw:typeof grecaptcha"); // "object"
await browser.close();
```

The page can notice what an `mw:` script does, as it would its own code, so keep
the rest isolated. An `mw:` script returns values, not handles. A fingerprint
probe run through a plain `page.evaluate()` reports the isolated world, not what
a site reads: load it as a page script or run it with `mw:`.

### Turn off ad blocking

uBlock Origin is on by default and runs in each browser, where it takes memory:
most in the first minute, less once it settles. If ads are already blocked elsewhere, such as by your proxy or
DNS, leave it out:

```ts
import { Camoucat } from "camoucat";

const browser = await Camoucat({ exclude_addons: ["UBO"] });
const page = await browser.newPage();
await page.goto("https://example.com");
await browser.close();
```

### Change uBlock Origin's settings

The bundled uBlock Origin starts from the settings in its own files. To change
them, edit a copy and load it instead:

1. Copy the `addons/UBO` folder of your browser build to a folder of your own. It
   is under `browsers` in the folder `camoucat path` prints.
2. Delete `camoucat-seed` from the copy. It holds the filters already compiled,
   and uBlock Origin does not read edited lists while it is there.
3. Edit the copy: `userSettingsDefault` in `js/background.js` holds the
   settings, and `assets/ublock/filters.min.txt` takes your own filters.

```ts
import { Camoucat } from "camoucat";

const browser = await Camoucat({
    exclude_addons: ["UBO"],
    addons: ["/path/to/my-ubo"],
});
const page = await browser.newPage();
await page.goto("https://example.com");
await browser.close();
```

The copy compiles its lists on every new profile, so its filters start a few
seconds after the browser. It does not follow browser updates. To block only a
few requests, Playwright's `page.route()` is simpler.

### Headless modes

| `headless:` | What runs | Notes |
|---|---|---|
| `false` (default) | A normal window | Needs a display. |
| `true` | Firefox headless | Draws on the GPU, as a window does. macOS and Windows pick it. On Linux it is the host's only GPU or the one it booted on, with or without a display; `gpu` or `CAMOUCAT_GPU` names another, and `gpu: "software"` turns it off. With no GPU it draws in software, and so it does, with a `LeakWarning`, on a host with several where none is the one it booted on and none is named. |
| `"virtual"` (deprecated) | A headed browser on a private Xvfb display | Linux only, needs `Xvfb` and `setpriv` (util-linux). Handled by `Camoucat()`, `NewBrowser()` and `launchServer()`. The display is 1x1 (1920x1080 for a Camoucat Pro `profile`) unless `CAMOUCAT_VIRTUAL_DISPLAY_SIZE` (e.g. `1920x1080x24`) says otherwise. Xvfb has no GPU: canvas and WebGL render in software. |
| `"virtual-gpu"` (deprecated) | A headed browser on a private, headless Xorg server bound to one GPU | Linux only, needs Xorg and the card's driver. Canvas and WebGL render on the card. Handled like `"virtual"`. |

On macOS a window comes to the front once, when the browser starts, and its pages and clicks
then leave the app you are in alone. `ignoreDefaultArgs: ["-foreground"]` keeps it in the background from the start.

The two virtual displays still work, and warn on a browser build whose own headless
mode renders natively: there `true` draws on the host's GPU, if it has one, and needs no Xvfb or Xorg. Older
builds do not warn, since a page can still tell their headless mode from a window.

```javascript
import { Camoucat } from "camoucat";

const browser = await Camoucat({ headless: "virtual-gpu", gpu: "0000:01:00.0", os: "linux" });
```

The card is named by `gpu` or `CAMOUCAT_GPU`, never guessed. Without root,
set the machine up once per card. This installs Xorg and its setuid wrapper,
lets the wrapper start Xorg for any user and installs the card's config. A
launch that fails for want of it ends its error with this command:

```bash
npx camoucat gpu-setup 0000:01:00.0 | sudo sh
```

The launch checks that the browser renders on the card, and the identity claims
that card. The Python README explains the selectors, the checks and the
errors: [The GPU display](https://github.com/CamouBrowser/camoucore/blob/main/python/camoucat/docs/README.md#the-gpu-display).

### Without internet

Only visiting a site needs the internet. Install once with `camoucat fetch`, or,
where a package manager supplies the browser, point `executable_path` or
`CAMOUCAT_EXECUTABLE_PATH` at its binary: nothing is downloaded then, and the
browser's directory can be read-only. The home directory has to be writable.

What does need it raises an error instead of guessing: looking up where a proxy
exits or this machine's public IP (`geoip: true`; pass `geoip` an IP to skip it),
the GeoIP database if `camoucat fetch` has not installed it, and a browser that is
not installed.

### Remote server

```javascript
import { launchServer } from "camoucat";

const server = await launchServer({ headless: true, port: 1234, ws_path: "camoucat" });
console.log(server.wsEndpoint());
```

Connect from any Playwright client with `firefox.connect(endpoint)`. A
persistent context cannot be served.

### Your own Playwright instance

`NewBrowser()` launches on a `BrowserType` you pass, and `launchOptions()`
returns the options for `firefox.launch()`:

```javascript
import { firefox } from "playwright-core";
import { NewBrowser, launchOptions } from "camoucat";

const browser = await NewBrowser(firefox, { os: "linux", headless: true });
await browser.close();

const plain = await firefox.launch(await launchOptions({ os: "linux", headless: true }));
await plain.close();
```

Prefer `NewBrowser()`: it also defaults new pages to no viewport when the
window size is spoofed, and to the host's own color scheme and motion settings.
`launchOptions()` returns Playwright's camelCase keys (`executablePath`,
`firefoxUserPrefs`), and does not handle `headless: "virtual"` or `"virtual-gpu"`.

### Human input

The browser does not humanize input: each Playwright call reaches the page as one native-looking event ([docs/humanize.md](../docs/humanize.md)). Humanization belongs to the driver. The `humanize` option picks an engine per channel, run in your own process:

```ts
import { Camoucat, myuri, raw } from "camoucat";

// `humanize: true` is myuri() on every channel
const browser = await Camoucat({
	humanize: {
		scroll: raw(),
		seed: 1234,
		settings: { mouse: { speedFactor: 2 }, typing: { wpm: 90 } },
	},
});
await browser.close();
```

- `myuri()` is [myuri](https://github.com/JWriter20/Myuri)'s smart actions, fitted to recordings of people on each OS and drawn for the launch identity's OS: the path, the press, the typing and the wheel turns, and the decisions around a click (scroll the element into view, choose the point, check that the press lands, try again when it does not). The package depends on it (`@jwriter20/myuri`), pinned to the release it was tested with.
- `cursory()` is another name for `myuri()`: myuri runs cursory's paths.
- `raw()` is Playwright as it is.
- A channel an object leaves out is `myuri()`. `humanize: null` or `false`, the default, is `raw()` everywhere.
- `settings` are [myuri's settings](https://github.com/JWriter20/Myuri#settings): mouse, scroll and typing speed, overshoot, typing mistakes and pauses. Pass any subset; the rest keep myuri's defaults, and an unknown key throws before launch. The `seed` draws one person around them, each speed within ±`variation` (0.2) of the value set; `{ variation: 0 }` plays them exactly.

### Replacing a part

Each piece of myuri is a part you can replace with a function of yours, in your own process. The rest stay myuri's, so a scroll of your own still serves myuri's clicks, and your move still ends where myuri presses.

```ts
import { setTimeout as sleep } from "node:timers/promises";
import { Camoucat, myuri } from "camoucat";

const browser = await Camoucat({
	humanize: {
		// a pause to look, then myuri's path
		mouse: myuri({
			move: async (page, x, y, { default: path, rng }) => {
				await sleep(100 + 200 * rng());
				await path();
			},
		}),
		// Playwright's own scroll; `default()` would be myuri's wheel turns
		scroll: myuri({
			intoView: (page, locator) => locator.scrollIntoViewIfNeeded(),
		}),
		settings: { typing: { wpm: 70 } },
		seed: 1234,
	},
});
const page = await browser.newPage();
await page.setContent('<button id="submit" style="margin-top:3000px">Send</button>');
await page.locator("#submit").click();
await browser.close();
```

| Channel | Part | Called as | myuri's part |
|---|---|---|---|
| `mouse` | `move` | `fn(page, x, y, ctx)` | a path from the cursor to (x, y) |
| | `press` | `fn(page, button, clickCount, ctx)` | the dwell, then each press and its hold |
| | `point` | `fn(page, box, attempt, ctx)`, returns `[x, y]` | where in the element's visible box to aim; `attempt` counts the misses |
| | `reaches` | `fn(page, locator, x, y, pressing, ctx)`, returns `null` or why it misses | whether a press at (x, y) lands on the element: not covered, enabled |
| `scroll` | `intoView` | `fn(page, locator, ctx)` | wheel turns until the element is in view, waiting for each scroll to land |
| | `wheel` | `fn(page, dx, dy, ctx)` | one scroll split into wheel notches |
| `keyboard` | `type` | `fn(page, text, ctx)` | keys at a person's rhythm, with the mistakes they make |
| | `key` | `fn(page, key, ctx)` | one key or chord (`"Enter"`, `"Control+a"`) |

`ctx` is `{ default, rng, play }`:

- `default(...args)` runs myuri's part, with the same arguments when given none. A part that only adjusts myuri wraps it.
- `rng()` returns a float in [0, 1) from the humanize seed's stream: one stream per browser, number for number what the Python launcher draws for that seed.
- `play(steps)` dispatches steps at their times, in ms from the start of the call: `["move", x, y, t]`, `["down" | "up", button, t]`, `["wheel", dx, dy, t]` (one wheel event each), `["key", key, "down" | "up", t]`, `["text", text, t]`. A slow round trip delays one step and never adds up. Bad steps reject before anything is sent.
- Playwright calls inside a part are Playwright's own: `page.mouse.move` in a move part moves the mouse once. A part that throws rejects the call.

What each channel drives:

| Channel | For |
|---|---|
| `mouse` | `Mouse.move`/`click`/`dblclick`; `click`, `dblclick`, `hover`, `check` and `uncheck` on a `Page`, `Frame` or `Locator`, and the click that focuses a field before `fill` |
| `keyboard` | `Keyboard.type`/`press`; `fill`, `type`, `press` on a `Page`, `Frame` or `Locator`, and `Locator.pressSequentially` |
| `scroll` | `Mouse.wheel`, `Locator.scrollIntoViewIfNeeded`, and bringing an element into view before a pointer action, fill or typing |

- A click that never reaches its element rejects with Playwright's `TimeoutError` at the call's timeout, naming what covers the point. `trial: true` goes to Playwright alone, and `force: true` skips the reach check.
- `ElementHandle` methods, `tap`, `dragAndDrop` and `dragTo` are Playwright's own.
- The wrappers belong to the browser `Camoucat()` launched. For a browser from `connect()`, launch it without humanize and call `attach(browser, humanize, os)` with its identity's OS. Over a network each event is a round trip, so the launcher warns. `launchServer()` refuses any engine but `raw()`.

### Camoucat Pro

Camoucat Pro is a paid service run beside the free launcher: a Pro build of the
browser, stored profiles whose identity and state follow them from machine to
machine, managed proxies, and WebGL drawn on a remote GPU. It needs a Camoucat
Pro key (`cfp_live_...`), and Pro has not opened to everyone yet. Without a key,
every Pro option, a Pro build and the Pro commands throw `ProNotLaunched`
before anything is downloaded or sent, and the message ends:

    We will be launching soon! Please join the waitlist here: camoubrowser.com

A launch that asks for nothing Pro is unchanged: it reads no key and calls no
Pro API.

The key comes from the `pro_key` option, then `CAMOUCAT_PRO_KEY`, then the one
`camoucat login` stored (`pro-credentials.json` in the launcher's config folder,
`~/.config/camoucat` on Linux; one stored under the old `camoufox` name is still
read). `camoucat login` signs in with a device code: it runs for an installed
Pro build, with `CAMOUCAT_PRO_API` set, or with a key already at hand. The API
is `CAMOUCAT_PRO_API`, else the one the Pro build names in its
`pro-build.json`, else `https://api.camoubrowser.com` (`api.camoufox.com`, its
former name, is the same API). Every request names the launcher as `camoucat-js/<version>`.
Each `CAMOUCAT_PRO_*` variable is also read under its old `CAMOUFOX_PRO_*` name.

```ts
import { Camoucat } from "camoucat";

const browser = await Camoucat({
	executable_path: "/opt/camoucat-pro/camoufox-bin", // a Pro build: pro-build.json beside it
	pro_key: "cfp_live_...",
	os: "windows",
	farm_gpu: false, // draw on this machine's GPU, not the render farm's
	headless: true,
});
console.log(browser.pro?.leaseId);
await browser.close();
```

A Pro build starts only with a lease, which the launcher mints, renews while
the browser runs and releases when it closes (`browser.pro`). A caller that
brings its own `CAMOU_LEASE_FILE` keeps it, and no lease is minted.

- **Nothing a standard build does is taken away.** A Pro build launches any
  `os` from any machine and draws on this machine's GPU.
- **The identity's OS**: Pro supports this machine's own OS, and Windows
  from Linux or Windows: a Mac presents macOS on its own GPU, a Linux machine
  Linux or Windows, a Windows machine Windows. An `os` left out is drawn from
  those. Any other `os` (a Windows identity on a Mac included) still launches,
  with a `LeakWarning` that Pro does not
  support it: it is rendered on this machine, with no Pro rendering for that OS
  and no render farm.
- **Rendering**: with `farm_gpu` left out, a Windows identity launched from
  Linux has its WebGL, WebGPU and canvas drawn on the render farm's GPU (when
  the lease grants one, and the identity claims that GPU); every other launch
  draws them on this machine. `farm_gpu: true` asks for the farm from Linux or
  Windows. A Mac never renders remotely: `farm_gpu: true` on a Mac throws `ValueError`.
  `farm_gpu: false` always draws here. Drawing here sets the Pro build's
  `camoufox.pro.render_local` pref (a value you set yourself wins).
  `farm_gpu: false` needs no key, and `headless: "virtual-gpu"` sets it.
- **Profiles**: `profile: "name"` (with `os`) launches a stored profile as a
  persistent context: its identity is the same on every launch, and its
  cookies and storage are restored before the launch and synced back when it
  closes. `warm_plan` is the plan a new profile is made with.
  `launchServer()` refuses `profile`.
- **Host profiles**: `profile: "studio-mac-01", os: "macos", hardware: "host"`
  makes a profile whose hardware is the machine it runs on. Pro draws and keeps
  its fonts and voices and syncs its state; the browser presents this machine's
  own platform, user agent, cores, screen, GPU and media devices, never drawn
  and never rendered on the farm. Every lease names this machine's class (OS,
  CPU, cores, memory, screen, and the model of the GPU this launch draws on:
  the card `gpu` names, else the primary one, or `software` when no GPU draws, as
  on Xvfb and with `gpu: "software"`), read from the OS before the launch, and
  the first one binds the profile to it. On another machine the profile still
  launches with that machine's hardware, and a `LeakWarning` says so. The
  launcher reports once what the started browser presents, and a `LeakWarning`
  says when its renderer is not the profile's. A `window` size is
  kept; `screen`, `webgl_config`, `cpu` or `canvas_noise: true` draw that hardware
  again, as a standard launch does, with a `LeakWarning` that the profile no
  longer presents its machine. With `headless: "virtual"`, every profile's
  virtual display is a 1920x1080 monitor, which a host profile presents.
- **A page's camera**: `camera(page)` controls the camera of one page while the
  browser runs. Until you call it, the camera is Firefox's: a page that asks for
  it raises the permission prompt.

  ```ts
  import { Camoucat, camera } from "camoucat";

  const browser = await Camoucat({ camera: true });
  const page = await browser.newPage();
  await page.goto("https://example.com");
  await camera(page).play("clip.mp4");
  ```

  `play(video)` allows the page the camera and has it show a file, or the URL of
  a stream (`rtsp://`, `http://`, `udp://`), in place of the test pattern. The
  page gets it through `getUserMedia` with the identity's camera label, modes
  and frame rate, cropped to the size it asks for. The video starts when the
  page turns the camera on. When it is over the page's track ends, and the
  camera is off and back to the prompt; `loop: true` repeats a file instead.
  A live stream is over when its source closes it; one that fails is tried again.
  `stop()` does the same at once, `allow()` lets the page use the camera with no
  video or goes on with the one playing, and `block()` refuses it. Each acts on
  that page only. A page that asks for the microphone in the same request still
  waits at the prompt, for the microphone. A second `play()` replaces the video
  while the page watches.

  It needs a Pro build whose cameras can play a video, an identity with a camera
  (`camera: true` draws one) and `ffmpeg` (`CAMOUCAT_FFMPEG` names another one), which
  runs only while the page has the camera on.
- **Managed proxies**: `managed: true`, or a `Managed` object, runs the launch
  behind a proxy paid from the account; any build takes it with a key.
- **Pro releases**: `camoucat fetch pro [version]` installs a Pro release for
  this machine (Linux x86-64, macOS arm64, ...), checks its signature with the
  public keys this package ships before it downloads, and makes it the build
  every launch uses.

## Launch options

`Camoucat()`, `NewBrowser()`, `launchServer()` and `launchOptions()` take one
options object. Camoucat's own options keep the Python package's snake_case
names. Any other key is passed to Playwright's `firefox.launch()` (or
`launchPersistentContext()`), in Playwright's camelCase.

| Option | Type | Default | Effect |
|---|---|---|---|
| `os` | `string \| string[]` | this machine's | `"windows"`, `"macos"`, `"linux"`, or a list to pick from. Another OS than this machine's needs Camoucat Pro, or `i_know_what_im_doing: true` to accept its leaks (see [Another OS than this machine's](#another-os-than-this-machines)). |
| `headless` | `boolean \| "virtual" \| "virtual-gpu"` | `false` | See [Headless modes](#headless-modes). |
| `gpu` | `string \| number` | `CAMOUCAT_GPU`, or the only GPU | The card for `headless: true` on Linux (there, unset, also the one the host booted on) and `headless: "virtual-gpu"`. Not taken by `launchOptions()`. |
| `require_gpu` | `boolean` | `true` | With `headless: "virtual-gpu"`, fail the launch when the browser does not render on the card; `false` warns. Not taken by `launchOptions()`. |
| `proxy` | `{ server, username?, password?, bypass? }` | none | Playwright proxy. A `socks5://` proxy can have a username and password too (RFC 1929), which Playwright alone refuses; the same holds for `NewContext()` and `newContext()`. |
| `proxy_dns` | `"exit"` or `"doh"` | `"exit"` | Who resolves names behind the launch proxy. `"exit"`: the proxy is given names. `"doh"`, behind a `socks5://` proxy only: the browser, by DNS over HTTPS through the proxy, as a Firefox at the exit resolves its own, so it sends real ECH. HTTP/3 and WebTransport over the proxy's UDP ASSOCIATE need a browser that carries them over SOCKS5, which no released Camoucat does yet. An HTTP proxy is always given names; `"doh"` with one throws `ValueError`. |
| `geoip` | `boolean \| string` | none | `true` finds the public IP (through `proxy` if set); a string uses that IP. Sets timezone, locale, geolocation and the WebRTC IP. Without a proxy, also decides whether IPv6 stays on. |
| `geoip_db` | `string` | the `camoucat set --geoip` choice | GeoIP database name, e.g. `"GeoIP AIO by daijro"`. |
| `locale` | `string \| string[]` | from `geoip`, else the drawn identity's | Locale(s), e.g. `"en-US"`. The first is used for `Intl`. |
| `humanize` | `boolean \| object` | every channel raw | Driver-side input. `true` is [`myuri()`](#human-input) on every channel; an object picks per channel (`mouse`, `keyboard`, `scroll`) `myuri()`, `myuri({ part: fn })` or `raw()`, an omitted channel being `myuri()`, plus an integer `seed` in [0, 2\*\*32) and myuri's `settings`. The browser never humanizes input; a number is refused. |
| `screen` | `Screen \| { max_width?, max_height?, min_width?, min_height? }` | the real display when headed | Bounds the generated screen. |
| `window` | `[number, number]` | generated | Fixed outer window size. |
| `fonts` | `string[]` | none | Extra font families on top of the OS's own. |
| `custom_fonts_only` | `boolean` | `false` | Use only `fonts`, not the OS fonts. Warns: the font set no longer matches the OS. |
| `addons` | `string[]` | none | Paths to extracted Firefox addons (folders with a `manifest.json`). |
| `exclude_addons` | `("UBO")[]` | none | Default addons to leave out. uBlock Origin blocks ads by default; `["UBO"]` turns it off. |
| `block_images` | `boolean` | `false` | Block image loading. Warns: some WAFs detect it. |
| `block_webrtc` | `boolean` | `false` | Disable WebRTC entirely. |
| `block_webgl` | `boolean` | `false` | Disable WebGL. Warns: many WAFs check for it. |
| `webgl_config` | `[vendor, renderer]` | drawn | Use one GPU BrowserForge has recorded for Firefox on `os`; any other pair throws. Needs `os`. |
| `cpu` | `{ arch?: "x86" \| "arm", manufacturer?: string }` | follows the GPU and cores, else x86 drawn | The CPU the identity computes as: canvas, Web Audio, Opus, relaxed-SIMD wasm and NaN signs differ between x86-64 and ARM64, and canvas and Opus between Intel and AMD. A manufacturer alone implies its arch. Per OS: macos x86 `intel`, arm `apple`; windows x86 `intel`/`amd`, arm `qualcomm`; linux x86 `intel`/`amd`, arm `apple`, `qualcomm`, `broadcom`, `nvidia`, `ampere`, `rockchip`, `mediatek`, `amlogic`, `allwinner`. A pair no machine on the OS has, or one the GPU contradicts, throws `ValueError`; without `os`, the OS is drawn among those with a recorded GPU for the CPU. By default an Apple GPU is Apple ARM, an Intel iGPU or Intel Mac Intel, a Radeon iGPU AMD, and 10, 14, 18, 22 or 28 logical cores Intel; otherwise x86, 81% Intel. ARM64 is emulated on an x86-64 host, and Intel or AMD x86-64 on an ARM64 host. |
| `canvas_noise` | `boolean` | on for another OS or GPU | Random canvas and WebGL readback, as in LibreWolf. Warns. See [The canvas on another OS](#the-canvas-on-another-os). |
| `camera` | `boolean` | none | Draw an identity of a machine that has a webcam. Otherwise some have one and some have none, as real machines do. Grants no page the camera. |
| `disable_coop` | `boolean` | `false` | Turn off Cross-Origin-Opener-Policy so elements in cross-origin iframes (such as the Turnstile checkbox) can be clicked. Warns. |
| `main_world_eval` | `boolean` | `false` | Allow `page.evaluate("mw:...")` and `mw:` init scripts to run in the page's own world. See [Reading a page's own variables](#reading-a-pages-own-variables). |
| `allow_addon_new_tab` | `boolean` | `false` | Let addons open tabs. Without it an addon's calls to do so fail: MetaMask cannot show its setup page, and Containerise, which swaps a tab for one in a container, closes the page. |
| `enable_cache` | `boolean` | `false` | Keep Firefox's page and request caches. Uses more memory. |
| `pin_cpu_cores` | `boolean` | `undefined` | Linux and Windows: pin the browser to as many cores as `navigator.hardwareConcurrency` claims, so a page timing parallel workers measures the same number. Unset pins where the OS can, `false` turns it off. The count is the identity's drawn one either way; macOS cannot pin, so a page there can measure the host's parallelism. Costs CPU and serializes concurrent launches. A pin the OS refuses (a restricted container) is a `LeakWarning`. |
| `fingerprint` | fingerprint object in the launcher's shape | drawn | Use this fingerprint instead of drawing one. Warns. |
| `fingerprint_preset` | `boolean \| object` | `undefined` | Opt into a recorded real-device preset instead of BrowserForge: `true` picks a random bundled one, an object uses that one. |
| `ff_version` | `number` | the browser's own | Firefox version to claim. Warns: a mismatch with the engine is detectable. |
| `config` | `object` | none | Raw Camoucat properties ([`properties.json`](https://github.com/daijro/camoucat/blob/main/browser/settings/properties.json)). Overrides the generated identity; manual identity keys warn. A value you set is always used; one no real machine with the rest of the identity reports prints a `LeakWarning` naming it, which `i_know_what_im_doing` does not silence. A `timezone` the browser does not know, such as `"utc"` for `"UTC"`, throws `InvalidPropertyType` before launch. |
| `firefox_user_prefs` | `object` | none | Extra Firefox prefs. |
| `args` | `string[]` | none | Extra browser command-line arguments. |
| `env` | `object` | a copy of `process.env` | Environment variables for the browser. |
| `executable_path` | `string` | the installed build | Use this binary. `CAMOUCAT_EXECUTABLE_PATH` sets it too. Raises with `browser`. |
| `browser` | `string` | the paired build | Launch another installed build: `"official/beta.20"`, `"beta.20"` or `"134.0.2-beta.20"`. Never downloads; warns like `camoucat set`. |
| `virtual_display` | `string` | none | Use an existing X display, e.g. `":99"`. |
| `i_know_what_im_doing` | `boolean` | `false` | Silence the leak warnings above, and accept an identity on another OS than this machine's. |
| `debug` | `boolean` | `false` | Print the config sent to the browser. |
| `pro_key` | `string` | `CAMOUCAT_PRO_KEY`, then the `camoucat login` key | Camoucat Pro key, for a Pro build's lease and the Pro options. See [Camoucat Pro](#camoucat-pro). |
| `profile`, `warm_plan` | `string` | none | Camoucat Pro: a stored profile (needs `os`), and the warm plan a new one is made with (`"none"`, `"standard"`, `"continuous"`). |
| `managed` | `boolean \| Managed` | none | Camoucat Pro: a managed proxy on any build. `false` asks for none. Throws `ValueError` with `proxy`. |
| `farm_gpu` | `boolean` | the farm for a Windows identity from Linux, else this machine | Camoucat Pro: `false` renders on this machine's GPU (needs no key); `true` on the render farm's (not on a Mac). |
| `hardware` | `string` | `"drawn"` | Camoucat Pro: `"host"` makes a new `profile` a host profile, presenting the machine it launches on; `"drawn"` draws its hardware. |
| `pool_profile` | `string` | none | Camoucat Pro's own pool warmer only. |

`Camoucat()` and `NewBrowser()` also take `persistent_context`, `user_data_dir`
and `from_options` (an object from `launchOptions()` to use as is; pass
`pin_cpu_cores: false` to `NewBrowser()` too, which does the pinning).
`launchServer()` also takes `port` and `ws_path`.

## CLI

`npx camoucat <command>`. The commands match the Python package's, and
`npx camoucat mcp` runs the MCP server ([docs/mcp.md](mcp.md)).

| Command | Options | What it does |
|---|---|---|
| `fetch [version]` | | Install the paired build (or, after `set`, the latest in the chosen channel), or `version` without making it active. A named or paired build is read from its own release; anything else syncs first. Exits non-zero when nothing is installed. |
| `sync` | `--spoof-os auto\|mac\|win\|lin`, `--spoof-arch auto\|x86_64\|i686\|arm64` | Refresh the list of available builds. |
| `set [specifier]` | `--geoip`, `--release` | Pin a build (`official/stable/134.0.2-beta.20`, or an installed Pro release as `pro/stable/<version>`) or follow a channel (`official/stable`). No specifier opens a picker. `--geoip` picks the GeoIP database instead; `--release` goes back to the paired build. |
| `active` | | Print the active build. A build that is chosen but not downloaded is marked `(not fetched)`. |
| `list [installed\|all]` | `--path` | List installed builds, or every available one. |
| `remove [version]` | `--select`, `-y/--yes` | Remove one build, pick one interactively, or (with no argument) everything. |
| `version` | | Package versions (the `camoucat` package, camoucore, BrowserForge, Playwright), the active build, the GeoIP database, and storage paths and sizes. |
| `path` | | Print the data directory (`~/.cache/camoucat` on Linux). |
| `test [url]` | `--executable-path <path>` | Open a headed browser with the Playwright inspector. |
| `server` | | Start a Playwright server and print its websocket endpoint. |
| `gpu-setup [gpu]` | | Print the root script that sets this machine up for `headless: "virtual-gpu"` on the card `gpu` names (or `CAMOUCAT_GPU`). Run it with `\| sudo sh`. |
| `gpu-xorg-config [gpu]` | | Print the Xorg config `headless: "virtual-gpu"` needs for the card `gpu` names (or `CAMOUCAT_GPU`). |
| `fetch pro [version]` | | Install the newest Camoucat Pro release for this machine, or `version`, and make it the build every launch uses; a plain `fetch` then follows Pro releases. Needs a Pro key ([Camoucat Pro](#camoucat-pro)). |
| `login` | | Sign in to Camoucat Pro with a device code and store a key for this machine. Without a Pro build, `CAMOUCAT_PRO_API` or a key it prints the waitlist and exits 1. |
| `logout` | | Delete the stored Camoucat Pro key. |
| `pro` | `--activate`, `--executable-path <path>`, `--os` | `--activate` mints a lease for the local Pro build, prints what it grants, and releases it; exits 0 only when granted. Needs a Pro key. |

Each release is paired with the one browser build it was built and tested with,
the same build as the Python release of the same version, and every launch uses
it until `camoucat set` chooses another. The Python README explains the rules:
[Which browser build is used](https://github.com/CamouBrowser/camoucore/blob/main/python/camoucat/docs/README.md#which-browser-build-is-used).

## Development

The tests compare this launcher's output with its Python twin's, so they need
a Python with this checkout's `python/` installed: the repository's `.venv`, or
`CAMOUCAT_PYTHON`. From the root of [camoucore](https://github.com/CamouBrowser/camoucore):

```bash
python3 -m venv .venv
.venv/bin/pip install -r python/requirements-dev.txt -e 'python[geoip]'
pnpm install
cd typescript
pnpm build            # tsc -> dist/, then copy the Python package's data files into dist/
pnpm test:camoucat    # records the golden fixtures from the Python twin, then runs vitest
pnpm check       # biome lint and format
pnpm typecheck   # tsc --noEmit
```

The data files (presets, fonts, voices, ...) have one copy, in
`python/camoucat/src/`. `DATA_FILES` in `typescript/camoucat/src/paths.ts` lists them, and the
build copies them into the package.

**Parity.** Before the suite runs, `typescript/camoucat/tests/golden-setup.ts` runs the scripts in
`typescript/camoucat/scripts/golden/`, which record the Python twin's output over fixed
inputs into `typescript/camoucat/tests/fixtures/` (git-ignored). The TypeScript tests must reproduce it
exactly, `launch_options()` byte for byte including the `CAMOU_CONFIG` blob. A
Python change that is not mirrored here fails `pnpm test:camoucat`. Use Python 3.14:
`pySum()` follows its `sum()`, and that test skips on 3.12 and 3.13.

The end-to-end suite launches a real browser through both launchers and
compares what a page sees:

```bash
CAMOUCAT_E2E=1 CAMOUCAT_EXECUTABLE=/path/to/camoucat-bin pnpm exec vitest run --project camoucat camoucat/tests/e2e.test.ts
```

**Releases.** The npm and PyPI packages are released together by
[`release.yml`](https://github.com/CamouBrowser/camoucore/blob/main/.github/workflows/release.yml), at the same version
([`RELEASING.md`](https://github.com/CamouBrowser/camoucore/blob/main/RELEASING.md)). `scripts/check-pack.mjs` checks
that the tarball carries every data file, installs into an empty project, and
works behind a wrapper built as RELEASING.md describes.
npm uploads use trusted publishing; no token is stored.

## Licence

MIT ([`LICENSE`](https://github.com/CamouBrowser/camoucore/blob/main/typescript/LICENSE)).
The browser itself is MPL-2.0. camoucore carries a port of NumPy's pairwise
summation, with its notice, and depends on `browserforge-js` and
[`python-random`](https://www.npmjs.com/package/python-random), a bit-exact port
of CPython's `random`, so seeded draws match the Python launcher.
