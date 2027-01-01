<div align="center">

# camoucat (Python)

#### The Python launcher for the Camoucat (formerly Camoufox) anti-detect browser.

</div>

`camoucat` drives the Camoucat browser through Playwright. On every launch it
draws a complete device identity from [fpgen](https://github.com/scrapfly/fingerprint-generator),
a model of real-world traffic, checks that the parts agree with each other, and
hands it to the browser, which spoofs it in C++. With a proxy and `geoip=True`
it also matches timezone, locale, geolocation and the WebRTC IP to the proxy's
exit IP.

The TypeScript launcher ([its reference](https://github.com/CamouBrowser/camoucore/blob/main/typescript/camoucat/docs/README.md)) is a port of this one
with the same options. Notes for AI coding agents are in
[`AGENTS.md`](https://github.com/daijro/camoucat/blob/main/AGENTS.md#using-camoucat).

## Camoucat was Camoufox

Camoucat is Camoufox's new name. What used the old name still works, so
nothing has to change at once:

| Old name | New name | |
|---|---|---|
| `pip install camoufox` | `pip install camoucat` | The `camoufox` package depends on `camoucat` at the same version. Importing it or running its command warns once, naming `camoucat`. |
| `import camoufox`, `Camoufox`, `AsyncCamoufox` | `import camoucat`, `Camoucat`, `AsyncCamoucat` | The same modules and classes. |
| the `camoufox` command | the `camoucat` command | The same CLI. |
| `CAMOUFOX_*` environment variables | `CAMOUCAT_*` | Both are read; when both are set, `CAMOUCAT_*` wins. Messages name the new one. |
| `~/.cache/camoufox` and `~/.config/camoufox` on Linux | `~/.cache/camoucat` and `~/.config/camoucat` | A folder under the old name keeps being used, so the browser is not downloaded again and your defaults file is still read. A new install, or a folder under the new name once it exists, uses the new one; for the browser's folder, the new name's counts once it holds an install, since the browser creates a cache folder under it on its first run. |
| Browser builds released as `camoufox-<version>-<build>-<os>.<arch>.zip`, holding `camoufox-bin`, `camoufox.exe` or `Camoufox.app` | `camoucat-<version>-<build>-<os>.<arch>.zip`, holding `camoucat-bin`, `camoucat.exe` or `Camoucat.app` | A build released under either name is found, installed and launched. |

The browser's repository and its release tags stay where they are,
[daijro/camoucat](https://github.com/daijro/camoucat).

## Install

```bash
pip install -U "camoucat[geoip]"
camoucat fetch
```

`camoucat` is the [daijro/camoucat](https://github.com/daijro/camoucat) repository's
package: a wrapper around this launcher, `camoucore.camoucat` in the
`camoucore` package, at the exact camoucore release that browser was tested
with, and the pin of that browser build (`camoucat_pin`). `import camoucat`
and `camoucore.camoucat` are the same modules. camoucore on its own fetches the
browser camoucore's CI tested it with.

| Requirement | Value |
|---|---|
| Python | 3.11 to 3.15 |
| Playwright | below 1.63 (installed as a dependency) |
| `pro` extra | needed for [Camoucat Pro](#camoucat-pro) profiles and `camoucat fetch pro`: `pip install -U "camoucat[geoip,pro]"` |
| `geoip` extra | needed for `geoip=`; downloads the [GeoIP All-in-One](https://github.com/daijro/geoip-all-in-one) database, refreshed once it is a week old (a failed refresh keeps the local copy, with a warning), into `~/.cache/camoucore/geoip` on Linux (camoucore's cache, shared by every launcher built on it) |

`camoucat fetch` installs the browser build this release is paired with, and
fpgen's model, pinned by sha256. Without it, the first launch downloads both.
It reads the build's release with one GitHub API call and exits non-zero
when it installs nothing. On a shared CI runner, set `GITHUB_TOKEN` to raise
GitHub's API rate limit.
Run `fetch` as the user that owns the Python environment if the browser will
run as someone else, for example while building a Docker image.
`camoucat remove` deletes everything that was downloaded.

## Usage

Camoucat returns ordinary Playwright objects, so existing Playwright code works
once the launch is changed.

### Sync and async

```python
from camoucat.sync_api import Camoucat

with Camoucat(headless=True) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
```

```python
import asyncio
from camoucat.async_api import AsyncCamoucat

async def main():
    async with AsyncCamoucat(headless=True) as browser:
        page = await browser.new_page()
        await page.goto("https://example.com")

asyncio.run(main())
```

### Proxy with a matching location

```python
from camoucat.sync_api import Camoucat

with Camoucat(
    proxy={"server": "http://proxy.example.com:8080", "username": "user", "password": "pass"},
    geoip=True,
) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
```

`geoip=True` looks up the exit IP through the proxy, then sets timezone,
locale, geolocation and the WebRTC IP from it. Pass an IP string instead to
skip the lookup.

Without a proxy, sites can reach this machine over IPv6. IPv6 stays on when the
machine's IPv6 address geolocates where the IPv4 identity does. Otherwise, the
browser behaves as on an IPv4-only network, and a `LeakWarning` says why.

### Persistent profile

```python
from camoucat.sync_api import Camoucat

with Camoucat(persistent_context=True, user_data_dir="profiles/alice") as context:
    page = context.new_page()
    page.goto("https://example.com")
```

With `persistent_context=True` the context manager yields a `BrowserContext`,
not a `Browser`.

### Keep a login between runs

Playwright's `storage_state` holds a context's cookies and `localStorage`. Save
it once logged in, and give it to a context of a later launch:

```python
from pathlib import Path

from camoucat.sync_api import Camoucat, NewContext

state = Path("alice.json")
with Camoucat(headless=True) as browser:
    context = NewContext(browser, storage_state=state if state.exists() else None)
    page = context.new_page()
    page.goto("https://example.com")
    # log in here if the page asks for it
    context.storage_state(path=state)
```

`browser.new_context(storage_state=...)` takes it too, and so does a browser
from `connect()`: a [remote server](#remote-server) cannot serve a persistent
profile, but it can serve this. The file logs in whoever has it, so keep it as
you would a password. Each launch draws a new identity, and a site that ties a
session to its device may ask for the login again.

### One browser, many identities

`NewContext()` gives each context its own identity (navigator, screen, WebGL,
fonts, voices, timezone, WebRTC IP), applied through
`add_init_script` before any page script runs.

```python
from camoucat.sync_api import Camoucat, NewContext

with Camoucat(headless=True, canvas_noise=True) as browser:
    alice = NewContext(browser)
    bob = NewContext(
        browser,
        proxy={"server": "http://proxy.example.com:8080", "username": "user", "password": "pass"},
    )
    alice.new_page().goto("https://example.com")
    bob.new_page().goto("https://example.com")
```

| `NewContext` argument | Effect |
|---|---|
| `preset` | Use this fingerprint preset dict instead of an fpgen draw. |
| `os` | `"windows"`, `"macos"` or `"linux"` for the drawn identity; by default the launch's. Another OS than this machine's raises `UnsupportedOSSpoof` on a standard browser, unless `i_know_what_im_doing=True` is passed here or at launch. On a browser without canvas noise, the host's OS, and anything else raises `ValueError`. |
| `ff_version` | Firefox major version claimed in the User-Agent. Defaults to the browser's own. |
| `webrtc_ip` | IPv4 or IPv6 address WebRTC reports. |
| `proxy` | Per-context proxy, in Playwright's format. The context is placed where the proxy exits: `webrtc_ip`, `timezone_id`, `locale` and `geolocation` each default to the exit IP's, looked up through the proxy unless all four are given, and `InvalidIP` is raised if the lookup fails. The browser's own traffic (the push connection every context shares) belongs to no context: it takes the launch `proxy`, or without one the first proxied context's, for the browser's life. |
| `geolocation` | `{"latitude": ..., "longitude": ...}`; also grants the `geolocation` permission. |
| `i_know_what_im_doing` | Accept the leaks of an identity on another OS. |
| anything else | Passed to Playwright's `new_context()`, overriding the generated value. |

`AsyncNewContext()` is the async twin.

A context's pages are the browser's window unless you pass `viewport=`; a
viewport is handed to Playwright as given.

Canvas noise belongs to the browser, not the context (see
[The canvas on another OS](#the-canvas-on-another-os)). On a browser without it,
every context claims the host's OS and GPU too, since its canvas renders there.
Contexts on another OS also need `canvas_noise=True`.

Text rendering belongs to the browser and its host. The fonts an identity
claims are bundled, but line metrics, per-script fallback, codec answers and
system colours come from the host's platform code, so a launch or context
claiming another OS than the host's renders text as the host does. Claim the
host's OS where that matters.

The browser's own OS also decides some things for all its contexts. A browser
launched as Windows on a Linux or macOS host (`os="windows"`, or drawn so)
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
user agent that asks for one raises `UnsupportedOSSpoof`. A list that names this machine's OS
uses that one, with a `LeakWarning`.

- **Camoucat Pro** renders Windows on a Linux machine. No build renders macOS on
  another machine, or another OS on a Mac.
- **`i_know_what_im_doing=True`** launches it anyway, leaks included. It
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
  Browser. Stock Firefox does not do this, so the launch prints a
  `LeakWarning`; the browser reads as a privacy-hardened Firefox rather than a
  stock one. The WebGL limits are the claimed GPU's as well, but this machine's
  driver enforces its own: where the claim is higher (`MAX_TEXTURE_SIZE` 32768
  on a driver that stops at 16384), an allocation at the claimed limit fails.
  The gap is widest on a server without a GPU. An identity on the host's OS that
  names no GPU has no such gap.

`canvas_noise=True` turns the protection on for any OS (and draws a GPU),
`canvas_noise=False` never.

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

To read what the page sees, launch with `main_world_eval=True` and start the
script with `mw:`:

```python
from camoucat import Camoucat

with Camoucat(headless=True, main_world_eval=True) as browser:
    page = browser.new_page()
    page.goto("https://www.google.com/recaptcha/api2/demo")
    page.evaluate("typeof grecaptcha")     # "undefined"
    page.evaluate("mw:typeof grecaptcha")  # "object"
```

The page can notice what an `mw:` script does, as it would its own code, so keep
the rest isolated. An `mw:` script returns values, not handles. A fingerprint
probe run through a plain `page.evaluate()` reports the isolated world, not what
a site reads: load it as a page script or run it with `mw:`.

### Turn off ad blocking

uBlock Origin is on by default and runs in each browser, where it takes memory:
most in the first minute, less once it settles. If ads are already blocked elsewhere, such as by your proxy or
DNS, leave it out:

```python
from camoucat.sync_api import Camoucat

with Camoucat(exclude_addons=["UBO"]) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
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

```python
from camoucat.sync_api import Camoucat

with Camoucat(exclude_addons=["UBO"], addons=["/path/to/my-ubo"]) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
```

The copy compiles its lists on every new profile, so its filters start a few
seconds after the browser. It does not follow browser updates. To block only a
few requests, Playwright's `page.route()` is simpler.

### Headless modes

| `headless=` | What runs | Notes |
|---|---|---|
| `False` (default) | A normal window | Needs a display. |
| `True` | Firefox headless | Draws on the GPU, as a window does. macOS and Windows pick it. On Linux it is the host's only GPU or the one it booted on, with or without a display; `gpu=` or `CAMOUCAT_GPU` names another, and `gpu="software"` turns it off. With no GPU it draws in software, and so it does, with a `LeakWarning`, on a host with several where none is the one it booted on and none is named. |
| `"virtual"` (deprecated) | A headed browser on a private Xvfb display | Linux only, needs `Xvfb` and `setpriv` (util-linux). Handled by `Camoucat`, `AsyncCamoucat`, `NewBrowser` and `launch_server`. The display is 1x1 (1920x1080 for a Camoucat Pro `profile`) unless `CAMOUCAT_VIRTUAL_DISPLAY_SIZE` (e.g. `1920x1080x24`) says otherwise. Xvfb has no GPU: canvas and WebGL render in software. |
| `"virtual-gpu"` (deprecated) | A headed browser on a private, headless Xorg server bound to one GPU | Linux only, needs Xorg and the card's driver. Canvas and WebGL render on the card. Handled like `"virtual"`. See [The GPU display](#the-gpu-display). |

On macOS a window comes to the front once, when the browser starts, and its pages and clicks
then leave the app you are in alone. `ignore_default_args=["-foreground"]` keeps it in the background from the start.

The two virtual displays still work, and warn on a browser build whose own headless
mode renders natively: there `True` draws on the host's GPU, if it has one, and needs no Xvfb or Xorg. Older
builds do not warn, since a page can still tell their headless mode from a window.

#### The GPU display

```python
from camoucat.sync_api import Camoucat

with Camoucat(headless="virtual-gpu", gpu="0000:01:00.0", os="linux") as browser:
    page = browser.new_page()
```

- **The card is named, never guessed.** `gpu=` (or `CAMOUCAT_GPU`) takes a PCI
  address, which is the stable choice, or an index in PCI address order, a
  render or card node (`renderD128`, `/dev/dri/card1`), `vendor:device` ids
  (`10de:2c02`) or a vendor name (`nvidia`). With several GPUs and no selector
  the launch raises `AmbiguousGpuSelection`; `GpuNotFound` and `NoGpuFound`
  mean what they say. `python -m camoucat gpu-xorg-config` lists the GPUs when
  the choice is ambiguous.
- **Without root, set the machine up once per card.** Xorg then runs through
  the setuid `Xorg.wrap`, which takes a config only from `/etc/X11` and needs
  `allowed_users=anybody` and `needs_root_rights=yes` in
  `/etc/X11/Xwrapper.config`. Stock Debian and Ubuntu ship
  `allowed_users=console`, which refuses a launch from ssh, systemd or a
  container. One command installs Xorg and the wrapper (with `apt-get`;
  elsewhere it says what to install), sets those two lines and installs the
  card's config. It is safe to run again:
  ```bash
  python -m camoucat gpu-setup 0000:01:00.0 | sudo sh
  ```
  A launch that fails for want of any of this ends its error with that
  command. The settings let any local user start a root X server.
  `gpu-xorg-config` prints just the card's config. As root, nothing is
  installed: a temporary config is used instead.
- **It leaves your desktop alone.** The server drives no monitor, shares the
  current VT and exits when the browser closes. If the active VT changes while
  it starts, the launch switches back, stops the server and raises
  `GpuVtTakeover`.
- **The launch checks the browser renders on the card.** A page draws WebGL
  and the launch waits up to 30 s (`CAMOUCAT_GPU_WAIT_S`) for the kernel to
  account GPU work to the browser. If it never does, the browser is closed and
  `GpuSoftwareFallback` is raised; `require_gpu=False` warns instead. There is
  no fallback to Xvfb.
- **The identity claims that card.** On the host's OS the identity claims the
  GPU Firefox reports, read on this display, so it is the card's and not the
  desktop's (see [The canvas on another OS](#the-canvas-on-another-os)).
- The browser gets `DISPLAY` and the X11 backend, and nothing that chooses a
  GL driver. These prefs default on, and `firefox_user_prefs` wins:
  `gfx.webrender.all`, `layers.acceleration.force-enabled`,
  `gfx.x11-egl.enabled`, `gfx.canvas.accelerated` and
  `gfx.canvas.accelerated.force-enabled`.

Every error here is a `VirtualDisplayError`.

### Remote server

Run Camoucat in one process and connect from any language Playwright supports:

```python
from camoucat.server import launch_server

launch_server(headless=True, geoip=True, port=1234, ws_path="camoucat")
```

It prints the websocket endpoint. Connect with
`playwright.firefox.connect("ws://localhost:1234/camoucat")`. A persistent
context cannot be served.

### Your own Playwright instance

`NewBrowser()` launches on a Playwright instance you already have, and
`launch_options()` returns the keyword arguments for
`playwright.firefox.launch()`:

```python
from playwright.sync_api import sync_playwright
from camoucat import NewBrowser, launch_options

with sync_playwright() as playwright:
    browser = NewBrowser(playwright, os="linux", headless=True)
    browser.close()

    browser = playwright.firefox.launch(**launch_options(os="linux", headless=True))
    browser.close()
```

Prefer `NewBrowser()`: it also defaults new pages to `no_viewport` when the
window size is spoofed, and to the host's own color scheme and motion settings.

### Defaults file

Every launch starts from
[`camoucat.defaults.json`](../camoucat.defaults.json), which lists each launch
option with its default, what it does and example values. An option passed to
the launch call always wins. To change a default for every launch on this
machine, write your own copy and edit it:

```sh
camoucat defaults   # writes ~/.config/camoucat/defaults.json on Linux, prints its path
```

Your copy may keep only the options you change, e.g. `{"headless": "virtual"}`.
`CAMOUCAT_DEFAULTS=<path>` reads another file. An unknown option, or a value of
another type than the default's, raises `ValueError`.

### Passthrough

`passthrough=True` launches the browser as this machine's own: no fingerprint
is drawn and nothing is injected, so pages read this machine's user agent,
screen, GPU, fonts, timezone and languages.

```python
from camoucat import Camoucat

with Camoucat(passthrough=True, headless=True) as browser:
    page = browser.new_page()
```

Behaviour options still apply: `proxy`, `headless`, `addons`, `humanize`,
`block_*`, `main_world_eval`. Options that set an identity (`os`, `config`,
`fingerprint`, `locale`, `geoip`, `screen`, `window`, `fonts`, `webgl_config`,
...) raise `ValueError` with it, and so do `preset`, `os`, `ff_version` and
`webrtc_ip` in `NewContext()` on its browser. With a proxy it warns: the
timezone and languages stay this machine's, not the exit's. A Camoucat Pro build
refuses it, since its lease grants an identity. On `headless="virtual"` the
display is 1920x1080 unless `CAMOUCAT_VIRTUAL_DISPLAY_SIZE` says otherwise.

### Camoucat Pro

Camoucat Pro is a paid service run beside the free launcher: a Pro build of the
browser, stored profiles whose identity and state follow them from machine to
machine, managed proxies, and WebGL drawn on a remote GPU. It needs a Camoucat
Pro key (`cfp_live_...`), and Pro has not opened to everyone yet. Without a key,
every Pro option, a Pro build and the Pro commands stop with `ProNotLaunched`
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
former name, is the same API). Every request names the launcher as `camoucat-python/<version>`.

```python
from camoucat import Camoucat

with Camoucat(
    executable_path="/opt/camoucat-pro/camoufox-bin",  # a Pro build: pro-build.json beside it
    pro_key="cfp_live_...",
    os="windows",
    farm_gpu=False,  # draw on this machine's GPU, not the render farm's
    headless=True,
) as browser:
    page = browser.new_page()
```

A Pro build starts only with a lease, which the launcher mints, renews while
the browser runs and releases when it closes (`browser.pro.lease_id`). A
caller that brings its own `CAMOU_LEASE_FILE` keeps it, and no lease is minted.

- **Nothing a standard build does is taken away.** A Pro build launches any
  `os` from any machine, draws on this machine's GPU, and takes
  `passthrough=True`.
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
  draws them on this machine. `farm_gpu=True` asks for the farm from Linux or
  Windows. A Mac never renders remotely: `farm_gpu=True` on a Mac raises `ValueError`.
  `farm_gpu=False` always draws here. Drawing here sets the Pro build's
  `camoufox.pro.render_local` pref (a value you set yourself wins).
  `farm_gpu=False` needs no key, and `headless='virtual-gpu'` sets it.
- **Passthrough**: `passthrough=True` on a Pro build mints a lease for this
  machine's own OS, rendered here, and the page sees this machine.
- **Profiles**: `profile="name"` (with `os`) launches a stored profile as a
  persistent context: its identity is the same on every launch, and its
  cookies and storage are restored before the launch and synced back when it
  closes. `warm_plan` is the plan a new profile is made with.
- **Host profiles**: `profile="studio-mac-01", os="macos", hardware="host"`
  makes a profile whose hardware is the machine it runs on. Pro draws and keeps
  its fonts and voices and syncs its state; the browser presents this machine's
  own platform, user agent, cores, screen, GPU and media devices, never drawn
  and never rendered on the farm. Every lease names this machine's class (OS,
  CPU, cores, memory, screen, and the model of the GPU this launch draws on:
  the card `gpu` names, else the primary one, or `software` when no GPU draws, as
  on Xvfb and with `gpu='software'`), read from the OS before the launch, and
  the first one binds the profile to it. On another machine the profile still
  launches with that machine's hardware, and a `LeakWarning` says so. The
  launcher reports once what the started browser presents, and a `LeakWarning`
  says when its renderer is not the profile's. A `window` size is
  kept; `screen`, `webgl_config`, `cpu` or `canvas_noise=True` draw that hardware
  again, as a standard launch does, with a `LeakWarning` that the profile no
  longer presents its machine. With `headless='virtual'`, every profile's
  virtual display is a 1920x1080 monitor, which a host profile presents.
- **A page's camera**: `camera(page)` controls the camera of one page while the
  browser runs. Until you call it, the camera is Firefox's: a page that asks for
  it raises the permission prompt.

  ```python
  from camoucat import Camoucat, camera

  with Camoucat(camera=True) as browser:
      page = browser.new_page()
      page.goto("https://example.com")
      camera(page).play("clip.mp4")
  ```

  `play(video)` allows the page the camera and has it show a file, or the URL of
  a stream (`rtsp://`, `http://`, `udp://`), in place of the test pattern. The
  page gets it through `getUserMedia` with the identity's camera label, modes
  and frame rate, cropped to the size it asks for. The video starts when the
  page turns the camera on. When it is over the page's track ends, and the
  camera is off and back to the prompt; `loop=True` repeats a file instead.
  A live stream is over when its source closes it; one that fails is tried again.
  `stop()` does the same at once, `allow()` lets the page use the camera with no
  video or goes on with the one playing, and `block()` refuses it. Each acts on
  that page only. A page that asks for the microphone in the same request still
  waits at the prompt, for the microphone. With the async API, await each call.
  A second `play()` replaces the video while the page watches.

  It needs a Pro build whose cameras can play a video, an identity with a camera
  (`camera=True` draws one) and `ffmpeg` (`CAMOUCAT_FFMPEG` names another one), which
  runs only while the page has the camera on.
- **Managed proxies**: `managed=True`, or a `camoucat.Managed(...)`, runs the
  launch behind a proxy paid from the account; any build takes it with a key.
- **Pro releases**: `camoucat fetch pro [VERSION]` installs a Pro release for
  this machine (Linux x86-64, macOS arm64, ...), checks its signature with the
  public keys this package ships before it downloads, and makes it the build
  every launch uses. When a launch uses that default build, a newer release of
  the same kind is installed and launched when the API publishes one. A build
  you name (`executable_path`, `browser=` or `CAMOUCAT_EXECUTABLE_PATH`) is
  launched exactly as named.

### Telemetry

Camoucat's Python launcher reports nothing by default. To opt in, pass
`telemetry=True` or set `"telemetry": true` in your [defaults file](#defaults-file).
An existing user defaults file that explicitly enables telemetry keeps doing so
after an upgrade; set it to `false` to opt out.

When enabled, Camoucat counts how often anti-bot providers let the browser through, so that
the success rates of proxy providers can be published, against no proxy, on the
Camoucat website. Every 10 minutes and when the browser closes, it sends:

- per provider (Cloudflare, Turnstile, DataDome, Akamai, PerimeterX, Kasada,
  Imperva, AWS WAF, hCaptcha, reCAPTCHA, Arkose Labs, Queue-it, F5 Shape,
  ThreatMetrix, Google BotGuard), the number of encounters that ended in
  success, a challenge, a block, or an outcome the browser cannot see;
- the launcher (`camoucat`), its version, the browser version, whether the identity
  claims another OS than this machine's, whether the launch is a passthrough
  one, and the proxy provider's domain only
  (`example.com`, or `none`).

The report payload excludes URLs, sites, page content, cookies, IP addresses,
the proxy's username, password, host or port, and explicit user or machine
identifiers. This does not hide network metadata: the receiving service sees
the connection's source address and timing. Reports use the Python launcher's
HTTP client, not the browser's configured proxy; system or environment proxy
settings may affect their route. Payload exclusions are not an anonymity
guarantee or a verification of the service's retention practices.

To turn reporting off, pass `telemetry=False`, set it to `false` in your
defaults file, or set `CAMOUCAT_TELEMETRY=0` or `DO_NOT_TRACK=1`. Environment
opt-outs also override an explicit `telemetry=True`. A failure to report never
affects the browser. `launch_server()` reports nothing: the client drives the
pages. The TypeScript Camoucat launcher does not currently attach a telemetry
reporter.

## Launch options

`Camoucat`, `AsyncCamoucat`, `NewBrowser`, `AsyncNewBrowser`, `launch_server`
and `launch_options` all take these keyword arguments, with defaults from the
[defaults file](#defaults-file). Any other keyword is
passed to Playwright's `firefox.launch()` (or `launch_persistent_context()`).

| Option | Type | Default | Effect |
|---|---|---|---|
| `passthrough` | `bool` | `False` | Present this machine: no identity is drawn or injected. See [Passthrough](#passthrough). |
| `telemetry` | `bool` | `False` | Report anti-bot outcomes. See [Telemetry](#telemetry). Not taken by `launch_options` or `launch_server`. |
| `os` | `str` or `list[str]` | this machine's | `"windows"`, `"macos"`, `"linux"`, or a list to pick from. Another OS than this machine's needs Camoucat Pro, or `i_know_what_im_doing=True` to accept its leaks (see [Another OS than this machine's](#another-os-than-this-machines)). |
| `headless` | `bool`, `"virtual"` or `"virtual-gpu"` | `False` | See [Headless modes](#headless-modes). |
| `gpu` | `str` or `int` | `CAMOUCAT_GPU`, or the only GPU | The card for `headless=True` on Linux (there, unset, also the one the host booted on) and `headless="virtual-gpu"`. See [The GPU display](#the-gpu-display). Not taken by `launch_options`. |
| `require_gpu` | `bool` | `True` | With `headless="virtual-gpu"`, fail the launch when the browser does not render on the card; `False` warns. Not taken by `launch_options`. |
| `proxy` | `dict` | none | Playwright proxy: `server`, `username`, `password`, `bypass`. A `socks5://` proxy can have a username and password too (RFC 1929), which Playwright alone refuses; the same holds for `NewContext()` and `new_context()`. |
| `proxy_dns` | `'exit'` or `'doh'` | `'exit'` | Who resolves names behind the launch proxy. `'exit'`: the proxy is given names. `'doh'`, behind a `socks5://` proxy only: the browser, by DNS over HTTPS through the proxy, as a Firefox at the exit resolves its own, so it sends real ECH. HTTP/3 and WebTransport over the proxy's UDP ASSOCIATE need a browser that carries them over SOCKS5, which no released Camoucat does yet. An HTTP proxy is always given names; `'doh'` with one raises `ValueError`. |
| `geoip` | `bool` or `str` | none | `True` finds the public IP (through `proxy` if set); a string uses that IP. Sets timezone, locale, geolocation and the WebRTC IP. Without a proxy, also decides whether IPv6 stays on. Needs the `geoip` extra. |
| `geoip_db` | `str` | the `camoucat set --geoip` choice | GeoIP database name, e.g. `"GeoIP AIO by daijro"`. |
| `locale` | `str` or `list[str]` | from `geoip`, else the drawn identity's | Locale(s), e.g. `"en-US"` or `["fr-FR", "en-US"]`. The first is used for `Intl`. |
| `humanize` | `bool \| dict` | off | Driver-side human input. The browser has none of its own: each Playwright input call is one event. `True` runs `myuri()` on every channel. A dict picks `myuri()`, `myuri(part=fn)` or `raw()` from `camoucat.humanize` per channel (`mouse`, `keyboard`, `scroll`; an omitted one is `myuri()`), plus an integer `seed` in [0, 2\*\*32) for its stream and myuri's `settings` (speeds, mistakes, pauses; [Human input](../README.md#human-input)). |
| `screen` | `camoucat.fingerprints.Screen` | the real display when headed | Bounds the generated screen: `Screen(max_width=1920, max_height=1080)`. |
| `window` | `(int, int)` | generated | Fixed outer window size. |
| `fonts` | `list[str]` | none | Extra font families on top of the OS's own. |
| `custom_fonts_only` | `bool` | `False` | Use only `fonts`, not the OS fonts. Warns: the font set no longer matches the OS. |
| `addons` | `list[str]` | none | Paths to extracted Firefox addons (folders with a `manifest.json`). |
| `exclude_addons` | `list[DefaultAddons \| str]` | none | Default addons to leave out. uBlock Origin blocks ads by default; `["UBO"]` turns it off. |
| `block_images` | `bool` | `False` | Block image loading. Warns: some WAFs detect it. |
| `block_webrtc` | `bool` | `False` | Disable WebRTC entirely. |
| `block_webgl` | `bool` | `False` | Disable WebGL. Warns: many WAFs check for it. |
| `webgl_config` | `(vendor, renderer)` | drawn | Use one GPU fpgen has recorded for Firefox on `os` (see `camoucat.webgl.firefox_gpus`); any other pair raises `ValueError`. Needs `os`. |
| `cpu` | `{'arch': 'x86' or 'arm', 'manufacturer': str}` | follows the GPU and cores, else x86 drawn | The CPU the identity computes as: canvas, Web Audio, Opus, relaxed-SIMD wasm and NaN signs differ between x86-64 and ARM64, and canvas and Opus between Intel and AMD. A manufacturer alone implies its arch. Per OS: macos x86 `intel`, arm `apple`; windows x86 `intel`/`amd`, arm `qualcomm`; linux x86 `intel`/`amd`, arm `apple`, `qualcomm`, `broadcom`, `nvidia`, `ampere`, `rockchip`, `mediatek`, `amlogic`, `allwinner`. A pair no machine on the OS has, or one the GPU contradicts, raises `ValueError`; without `os`, the OS is drawn among those with a recorded GPU for the CPU. By default an Apple GPU is Apple ARM, an Intel iGPU or Intel Mac Intel, a Radeon iGPU AMD, and 10, 14, 18, 22 or 28 logical cores Intel; otherwise x86, 81% Intel. ARM64 is emulated on an x86-64 host, and Intel or AMD x86-64 on an ARM64 host. |
| `canvas_noise` | `bool` | on for another OS or GPU | Random canvas and WebGL readback, as in LibreWolf. Warns. See [The canvas on another OS](#the-canvas-on-another-os). |
| `camera` | `bool` | none | Draw an identity of a machine that has a webcam. Otherwise some have one and some have none, as real machines do. Grants no page the camera. |
| `disable_coop` | `bool` | `False` | Turn off Cross-Origin-Opener-Policy so elements in cross-origin iframes (such as the Turnstile checkbox) can be clicked. Warns. |
| `main_world_eval` | `bool` | `False` | Allow `page.evaluate("mw:...")` and `mw:` init scripts to run in the page's own world. See [Reading a page's own variables](#reading-a-pages-own-variables). |
| `allow_addon_new_tab` | `bool` | `False` | Let addons open tabs. Without it an addon's calls to do so fail: MetaMask cannot show its setup page, and Containerise, which swaps a tab for one in a container, closes the page. |
| `enable_cache` | `bool` | `False` | Keep Firefox's page and request caches. Uses more memory. |
| `pin_cpu_cores` | `bool` | `None` | Linux and Windows: pin the browser to as many cores as `navigator.hardwareConcurrency` claims, so a page timing parallel workers measures the same number. `None` pins where the OS can, `False` turns it off. The count is the identity's drawn one either way; macOS cannot pin, so a page there can measure the host's parallelism. Costs CPU and serializes concurrent launches. A pin the OS refuses (a restricted container) is a `LeakWarning`. |
| `fingerprint` | fpgen fingerprint `dict` | drawn | Use this fpgen fingerprint instead of drawing one. Warns. |
| `fingerprint_preset` | `bool` or `dict` | `None` | Opt into a recorded real-device preset instead of fpgen: `True` picks a random bundled one, a dict uses that one. |
| `ff_version` | `int` | the browser's own | Firefox version to claim. Warns: a mismatch with the engine is detectable. |
| `config` | `dict` | none | Raw Camoucat properties ([`properties.json`](https://github.com/daijro/camoucat/blob/main/browser/settings/properties.json)). Overrides the generated identity; manual identity keys warn. A value you set is always used; one no real machine with the rest of the identity reports prints a `LeakWarning` naming it, which `i_know_what_im_doing` does not silence. A `timezone` the browser does not know, such as `"utc"` for `"UTC"`, raises `InvalidPropertyType` before launch. |
| `firefox_user_prefs` | `dict` | none | Extra Firefox prefs. |
| `args` | `list[str]` | none | Extra browser command-line arguments. |
| `env` | `dict` | a copy of the environment | Environment variables for the browser. |
| `executable_path` | `str` or `Path` | the installed build | Use this binary. `CAMOUCAT_EXECUTABLE_PATH` sets it too. Raises with `browser`. |
| `browser` | `str` | the paired build | Launch another installed build: `"official/beta.20"`, `"beta.20"` or `"134.0.2-beta.20"`. Never downloads; warns like `camoucat set`. |
| `virtual_display` | `str` | none | Use an existing X display, e.g. `":99"`. |
| `i_know_what_im_doing` | `bool` | `False` | Silence the leak warnings above, and accept an identity on another OS than this machine's. |
| `debug` | `bool` | `False` | Print the config sent to the browser. |
| `pro_key` | `str` | `CAMOUCAT_PRO_KEY`, then the `camoucat login` key | Camoucat Pro key, for a Pro build's lease and the Pro options. See [Camoucat Pro](#camoucat-pro). |
| `profile`, `warm_plan` | `str` | none | Camoucat Pro: a stored profile (needs `os`), and the warm plan a new one is made with (`"none"`, `"standard"`, `"continuous"`). |
| `managed` | `bool` or `Managed` | none | Camoucat Pro: a managed proxy on any build. `False` asks for none. Raises `ValueError` with `proxy`. |
| `farm_gpu` | `bool` | the farm for a Windows identity from Linux, else this machine | Camoucat Pro: `False` renders on this machine's GPU (needs no key); `True` on the render farm's (not on a Mac). |
| `hardware` | `str` | `"drawn"` | Camoucat Pro: `"host"` makes a new `profile` a host profile, presenting the machine it launches on; `"drawn"` draws its hardware. |
| `pool_profile` | `str` | none | Camoucat Pro's own pool warmer only. |

`NewBrowser` and `AsyncNewBrowser` also take `persistent_context` and
`from_options` (a dict from `launch_options()` to use as is; pass
`pin_cpu_cores=False` to `NewBrowser()` too, which does the pinning).

## CLI

`camoucat <command>`, or `python -m camoucat <command>`.

| Command | Options | What it does |
|---|---|---|
| `fetch [VERSION]` | | Install the paired build (or, after `set`, the latest in the chosen channel), or `VERSION` without making it active. A named or paired build is read from its own release; anything else syncs first. Exits non-zero when nothing is installed. |
| `sync` | `--spoof-os auto\|mac\|win\|lin`, `--spoof-arch auto\|x86_64\|i686\|arm64` | Refresh the list of available builds from every repository. |
| `set [SPECIFIER]` | `--geoip`, `--release` | Pin a build (`official/stable/134.0.2-beta.20`) or follow a channel (`official/stable`). No specifier opens a picker. `--geoip` picks the GeoIP database instead; `--release` goes back to the paired build. |
| `active` | | Print the active build. A build that is chosen but not downloaded is marked `(not fetched)`. |
| `list [installed\|all]` | `--path` | List installed builds, or every available one, as a tree. |
| `remove [VERSION]` | `--select`, `-y/--yes` | Remove one build, pick one interactively, or (with no argument) the whole data directory. |
| `version` | | Package versions (the `camoucat` package, camoucore, BrowserForge, Playwright), the active build and whether it is the latest in its channel, the GeoIP database, and storage paths and sizes. |
| `path` | | Print the data directory (`~/.cache/camoucat` on Linux). |
| `defaults` | | Write your own copy of the [defaults file](#defaults-file), unless you have one, and print its path. |
| `test [URL]` | `--executable-path PATH` | Open a headed browser with the Playwright inspector. |
| `server` | | Start a Playwright server with default options and print its websocket endpoint. |
| `gpu-setup [GPU]` | | Print the root script that sets this machine up for `headless="virtual-gpu"` on the card `GPU` names (or `CAMOUCAT_GPU`). Run it with `\| sudo sh`. |
| `gpu-xorg-config [GPU]` | | Print the Xorg config `headless="virtual-gpu"` needs for the card `GPU` names (or `CAMOUCAT_GPU`). |
| `fetch pro [VERSION]` | | Install the newest Camoucat Pro release for this machine, or `VERSION` (`159.0-pro.12`), and make it the build every launch uses; a plain `fetch` then follows Pro releases. Needs a Pro key ([Camoucat Pro](#camoucat-pro)). |
| `login` | | Sign in to Camoucat Pro with a device code and store a key for this machine. Without a Pro build, `CAMOUCAT_PRO_API` or a key it prints the waitlist and exits 1. |
| `logout` | | Delete the stored Camoucat Pro key. |
| `pro` | `--activate`, `--executable-path PATH`, `--os` | `--activate` mints a lease for the local Pro build, prints what it grants, and releases it; exits 0 only when granted. Needs a Pro key. |

`set` and `fetch` read builds from these repositories (`repos.yml`):

| Name | Repository |
|---|---|
| Official | `daijro/camoucat` |
| CoryKing | `coryking/camoufox` |
| JWriter20 | `JWriter20/camoufox` |

https://github.com/user-attachments/assets/992b1830-6b21-4024-9165-728854df1473

### Which browser build is used

Each release of this package is paired with the one browser build it was built
and tested with. `camoucat fetch` installs that build and every launch uses it,
even when other builds are installed and even when the paired build is a
prerelease. A launch with the paired build missing downloads it first, so
upgrading the package never runs a browser it was not tested with.

`camoucat set` overrides the pairing. The choice is kept, and each launch warns
that the build differs from the paired one. `camoucat set --release` goes back.
The `browser` launch option overrides it for one launch, the same way: the named
build must already be installed, and nothing is downloaded.

Every browser release declares the interface it speaks, and the package refuses
one it cannot drive: `sync` leaves it out, `fetch` refuses it, and a launch
fails, each saying which package upgrade is needed. Once a sync has seen such a
build, every launch warns that the package needs upgrading.

A development checkout (installed from the repository, not from PyPI) is
paired with nothing and follows its channel, `official/stable` by default.

## Development

From the root of [camoucore](https://github.com/CamouBrowser/camoucore):

```bash
python3 -m venv .venv
.venv/bin/pip install -r python/requirements-dev.txt -e 'python[geoip]'
.venv/bin/python -c 'from camoucore.browserforge_model import ensure_browserforge_data; ensure_browserforge_data()'
cd python && ../.venv/bin/python -m pytest camoucat/tests
```

That is the suite CI's `python camoucat` job runs. Without the wrapper
installed, `python -m camoucore.camoucat <command>` is the CLI. Which suite covers which change is in
[`AGENTS.md`](https://github.com/CamouBrowser/camoucore/blob/main/AGENTS.md).

## Licence

MIT ([`LICENSE`](https://github.com/CamouBrowser/camoucore/blob/main/python/LICENSE)). The browser itself is MPL-2.0.
