<div align="center">

# camouwolf (Python)

#### The Python launcher for the Camouwolf anti-detect browser.

</div>

`camouwolf` drives the Camouwolf browser, a patched Chromium, through
Playwright. It is the Chromium counterpart of
[Camoucat](https://github.com/daijro/camoucat)'s Python launcher and keeps its
API: on every launch it draws a Chrome device identity from
[fpgen](https://github.com/scrapfly/fingerprint-generator), a model of
real-world traffic, checks that the parts agree with each other, and hands it
to the browser, which answers with it from C++.

## Install

```bash
pip install -U "camouwolf[geoip]"
camouwolf fetch
```

`camouwolf` is the [CamouBrowser/camouwolf](https://github.com/CamouBrowser/camouwolf) repository's
package: a wrapper around this launcher, `camoucore.camouwolf` in the
`camoucore` package, at the exact camoucore release that browser was tested
with, and the pin of that browser build (`camouwolf_pin`). `import camouwolf`
and `camoucore.camouwolf` are the same modules. camoucore on its own fetches
the browser camoucore's CI tested it with.

`camouwolf fetch` installs the browser from the
[CamouBrowser/camouwolf](https://github.com/CamouBrowser/camouwolf) releases, checks
the BrowserForge model (it ships inside the `browserforge` package), the GeoIP database, and the default addon (uBlock Origin Lite,
from the release pinned in `python/camouwolf/src/data/ubo.json`).

### Without internet

Only visiting a site needs the internet. Install once with `camouwolf fetch`, or,
where a package manager supplies the browser, point `executable_path` or
`CAMOUWOLF_EXECUTABLE_PATH` at its binary: nothing is downloaded then, and the
browser's directory can be read-only. The home directory has to be writable.
`camouwolf fetch` also installs the default addon; without it, pass its unpacked
directory in `addons` and `exclude_addons=[DefaultAddons.UBO]`. Telemetry that cannot be sent is dropped.

What does need it raises an error instead of guessing: looking up where a proxy
exits or this machine's public IP (`geoip=True`; pass `geoip` an IP to skip it),
the GeoIP database if `camouwolf fetch` has not installed it, and a browser that is
not installed.

The parts that do not depend on the browser engine -- locales, GeoIP, proxy
lookup, the BrowserForge data package, the virtual display -- come from
[camoucore](https://github.com/CamouBrowser/camoucore), which the Camoucat
launcher shares. The GeoIP database and the BrowserForge data are therefore one copy
per machine, whichever launcher fetched them.

| Requirement | Value |
|---|---|
| Python | 3.11 to 3.15 |
| Playwright | below 1.63 (installed as a dependency) |

## Use

```python
from camouwolf.sync_api import Camouwolf

with Camouwolf(headless="virtual", humanize=True) as browser:
    page = browser.new_page()
    page.goto("https://example.com")
```

`camouwolf.async_api.AsyncCamouwolf` is the same with `async with`.
`NewBrowser(playwright, ...)` / `AsyncNewBrowser` launch on a Playwright
instance you own, and `launch_options(...)` returns the options for
`playwright.chromium.launch()` (pass them back as `from_options=`).

### Options

| Option | What it does |
|---|---|
| `os` | `"windows"`, `"macos"`, `"linux"`, or a list. Default: this machine's own; set another default for yourself with `camouwolf defaults`. Another OS needs Camouwolf Pro, which renders Windows on a Linux machine (its default there is either). A standard build raises `UnsupportedOSSpoof` unless `i_know_what_im_doing=True`; from a list that names this machine's OS it uses that one, with a `LeakWarning`. |
| `screen`, `window` | Constrain the drawn screen (`camouwolf.fingerprints.Screen`); fix the outer window size. |
| `fingerprint` | An fpgen Chrome fingerprint to use instead of drawing one. |
| `webgl_config` | A `(vendor, renderer)` pair fpgen has recorded from Chrome on `os`; the identity is drawn from a machine with that GPU. |
| `fingerprint_preset` | A device recorded from real Chrome, in Camoucat's preset format (user agent, cores, touch points, screen, GPU, timezone); the rest is drawn from a machine fpgen recorded with that GPU. |
| `cpu` | `{"arch": "x86" \| "arm", "manufacturer": "intel" \| "amd" \| "apple" \| "qualcomm"}`, either key optional. Narrows the drawn machine: the GPU it comes with, the OS, and `userAgentData`'s architecture; a CPU no machine has with the GPU raises `ValueError`. The drawn CPU also sets `cpu:identity`, so Skia and Opus compute as that CPU does (0048); an x86 identity on an ARM host can only be the host's arithmetic and warns. |
| `config` | Config keys set directly; they win over drawn values. An unknown key raises `UnknownProperty`, and an unknown `timezone` raises `InvalidPropertyType`. |
| `locale` | The UI and `Intl` locale (`--lang`), `navigator.languages`, and the `Accept-Language` header. One locale claims Chrome's default list for it (`de-DE` is `de-DE, de, en-US, en`); a non-persistent context serves that default for the first of a longer list, as Chrome does off the record. The identity is drawn from a machine set up in that language where fpgen records one, so its voices and fonts follow it; with `geoip`, the place's language does the same. |
| `geoip`, `proxy` | `geoip=True` (or an IP) sets the timezone, locale and geolocation from the exit IP. The geolocation permission stays at `prompt`, as in Chrome before a site asks; grant it with `permissions=["geolocation"]` on a context. A proxy's `username` and `password` go to the browser in its config, not on the command line or to Playwright, and the browser answers the proxy's challenge itself; Playwright would answer an HTTP proxy's by intercepting every request, which turns the cache off. A context's own proxy is still Playwright's to authenticate. Without a proxy, the browser behaves as on an IPv4-only network unless this host's IPv6 address geolocates to the same place, so a site reached over IPv6 cannot see an address elsewhere. |
| `headless` | `True` (Chromium headless), `False`, `"virtual"` (headed on Xvfb), `"virtual-gpu"` (headed on a headless Xorg bound to `gpu`; `require_gpu`). On Linux, `True` renders WebGL and canvas on the host's GPU through EGL (`--use-angle=gl-egl`), as headed does, when one launch through it reads a hardware renderer (once per binary and environment); on a host without one it keeps SwiftShader, as headed does there. A caller's own `--use-angle=` or `--use-gl=` wins. `True` also gives the browser the identity's screen (`--screen-info`), so fullscreen and maximize fill it. |
| `humanize` | `True`, or a dict of [myuri](https://pypi.org/project/myuri/) engines per channel, plus an integer `seed` and myuri's `settings` (the seed draws one person around them; `{"variation": 0}` plays them as given). Runs in the driver, as in Camoucat. |
| `fonts`, `custom_fonts_only` | Extra font families to report installed; or only those. |
| `addons`, `exclude_addons` | Unpacked extension directories; `DefaultAddons.UBO` is uBlock Origin Lite, installed without the rules that add a `Permissions-Policy` header to every page (a page would read features such as idle-detection as `denied`, where Chrome answers `prompt`). Extensions run only with `persistent_context=True`: Chromium runs none in the incognito-like contexts of a non-persistent launch (the launch warns). |
| `block_images`, `block_webrtc`, `block_webgl`, `enable_cache` | As named. `enable_cache` is on by default; `False` leaves the browser with no usable HTTP cache, which a page can see. `block_webrtc` keeps WebRTC to TCP through the proxy. Without it, a proxied launch's WebRTC looks like a machine's at the proxy's exit: UDP goes through a SOCKS5 proxy's relay and through no other proxy, and with `geoip` its address is the exit's. |
| `instant_animations`, `show_cursor` | Finish every finite animation at once (a page reads the zero duration back, so it warns); show a ripple where automation clicks, in the overlay a page cannot read. |
| `disable_coop`, `allow_addon_new_tab` | Ignore `Cross-Origin-Opener-Policy` (warns); let extensions open tabs and windows of their own, which they cannot by default. |
| `config={"certificates": [...]}`, `config={"certificatePaths": [...]}` | CA certificates (base64 DER, or PEM or DER files) trusted for this launch, for a proxy that terminates TLS. |
| `chromium_prefs` | Merged into the profile's `Preferences`; needs `persistent_context=True` and `user_data_dir`. |
| `chrome_version` | Claim another Chromium milestone than the browser's (warns). |
| `canvas_noise` | Brave's canvas farbling. Unset, it is on (with a warning) when the identity is on another OS than this host. `True` or `False` forces it. |
| `rendering` | What draws WebGL, WebGPU and canvas, and which GPU a page is told of. `"host"`: this machine's own GPU, or software rendering where it has none, under its real name. `"spoofed"`: rendered the same way, but named as a GPU recorded from another machine; a page that tests that GPU's limits or speed can tell, so it warns. `"pro"`: a real GPU in the render farm; Camouwolf Pro only, which is not released yet, so it raises `ProNotAvailable`. Unset, it is `"host"` for an identity on this host's OS that names no GPU or CPU, else `"spoofed"`. |
| `pin_cpu_cores` | Pin the browser to as many cores as the identity reports. A pin the OS refuses (a restricted container) is a `LeakWarning`. |
| `args`, `env` | Extra switches and environment. |
| `executable_path` | A specific build; `CAMOUWOLF_EXECUTABLE_PATH` does the same. |
| `passthrough` | Launch as this machine, with nothing spoofed ([Passthrough](#passthrough)). |
| `telemetry` | `False` sends no telemetry ([Telemetry](#telemetry)). |
| `persistent_context`, `from_options`, `debug`, `i_know_what_im_doing` | As in Camoucat. `debug` also sends Chromium's log to stderr, and prints the config with proxy passwords masked. |

### How the identity reaches the browser

The identity is JSON in the environment variables `CAMOU_CONFIG_1..N`, never on
the command line: argv is readable in `/proc/<pid>/cmdline` and Chromium copies
much of it to its renderers. The keys and their types are in
[`data/properties.json`](https://github.com/CamouBrowser/camoucore/blob/main/python/camouwolf/src/data/properties.json).
Keys marked `"carriedBy": "launcher"` are not read by the browser: the launcher
turns them into `--window-size` / `--window-position` and the context's
geolocation.

`camouwolf.switches` audits the command line: automation markers
(`--enable-automation`) and switches a page can measure (`--disable-web-security`)
are dropped, Playwright's software WebGL fallback (`--enable-unsafe-swiftshader`)
is kept except with `passthrough` (a person's Chrome on a host with no GPU has no
WebGL, but sites that need it would then fail), and a switch that would contradict the identity (`--user-agent`,
`--lang`, `--window-size`, ...) raises, naming the option to use instead.
`camouwolf.clienthints` derives the user agent and every `Sec-CH-UA-*` value
from one identity and refuses a launch where they disagree.

### Contexts

`new_context()` and `new_page()` keep the launch's identity, and default to
`no_viewport=True` and to the host's own media features (Playwright's defaults
are emulation overrides).

`NewContext(browser, ...)` makes a context that is another machine: its pages,
workers, request headers, client hints, WebRTC addresses, GPU and fonts answer
with an identity drawn for it, so two contexts of one browser look like two
devices. It keeps the browser's OS, screen, window and core count, which one
browser process cannot vary; `os` must be the launch's. `fingerprint`,
`config`, `webgl_config`, `fonts` and `custom_fonts_only` work as at launch,
for that context, and `webrtc_ip`, `locale` and `timezone_id` are its own.
Options its pages would contradict (`user_agent`, `screen`, ...) raise
`IncoherentIdentity`, and `storage_state` with origins' localStorage raises
(the context takes its identity before its first page).

A context with its own `proxy` is placed where that proxy exits: its timezone,
locale, position and WebRTC address are the exit IP's, looked up through the
proxy (needs the `geoip` extra), and a failed lookup raises `InvalidIP`.
Without a proxy it leaves from the browser's address and keeps the launch's
place and languages.

### A page's camera

On a Camouwolf Pro build, `camera(page)` controls the camera of one page while the
browser runs. Until you call it, the camera is the browser's: a page that asks for
it gets the permission prompt, or an error if this machine has no camera.

```python
from camouwolf import Camouwolf, camera

with Camouwolf() as browser:
    page = browser.new_page()
    page.goto("https://example.com")
    camera(page).play("clip.mp4")
```

`play(video)` gives the page a webcam, allowed, that shows a file, or the URL of a
stream (`rtsp://`, `http://`, `udp://`). The page gets it through `getUserMedia`,
at the size it asks for. Call it before the page asks for the camera. The video
starts when the page turns the camera on. When it is over the page's track ends,
and the camera is as it was before; `loop=True` repeats a file instead. A live
stream is over when its source closes it; one that fails is tried again. `stop()`
does the same at once. `block()` refuses the page the camera, and `allow()` lets it
use the video that is playing or, with none, this machine's camera. A second
`play()` replaces the video while the page watches. Each acts on that page only.
With the async API, await each call.

It needs `ffmpeg` (`CAMOUWOLF_FFMPEG` names another one), which runs only while the
page has the camera on.

### Defaults file

Every option that is not passed to the launch call takes its value from
[`camouwolf.defaults.json`](https://github.com/CamouBrowser/camoucore/blob/main/python/camouwolf/src/camouwolf.defaults.json), which also says what
each option does. To change a default for yourself, run `camouwolf defaults`:
it copies that file to your user config directory, prints the path, and your
copy's `"default"` values then win over the packaged ones. It may also be just
`{"telemetry": false}`. `CAMOUWOLF_DEFAULTS=<path>` reads it from elsewhere.
An unknown option or a value of the wrong type in it raises. A value passed
to `Camouwolf()`, `NewBrowser()` or `launch_options()` wins over both files.

### Passthrough

`passthrough=True` launches the browser as the machine it runs on: no identity
is drawn, and the user agent, screen, GPU, fonts, timezone and languages are
the host's. Proxy, `block_*`, `headless`, `humanize`, addons and the automation
hiding still apply. An option that sets the identity (`os`, `locale`, `geoip`,
`config`, `fingerprint`, `screen`, `window`, `fonts`, ...) raises `ValueError`
alongside it, and a proxy warns, since the host's timezone and languages then
disagree with the exit. Contexts keep the host's identity; `NewContext()`
raises.

### Telemetry

Camouwolf sends anonymous counts of how pages behind anti-bot systems treated
each launch, to publish proxy providers' success rates (against no proxy, by
release, cross-OS or not) on the Camoucat website.

- **Collected:** per anti-bot provider (Cloudflare, Turnstile, DataDome,
  Akamai, PerimeterX, Kasada, Imperva, AWS WAF, hCaptcha, reCAPTCHA, Arkose
  Labs, Queue-it, Shape, ThreatMetrix, Google BotGuard), how many encounters
  ended in success, challenge, block or unknown; and the launcher and its
  version, the browser version, whether the launch is cross-OS (an
  identity OS other than the host's) or passthrough, and the proxy provider's
  domain (`none` without a proxy).
- **Never sent:** URLs, sites, page content, cookies, IP addresses, the
  proxy's username, password, host or port, or anything that identifies you or
  this machine. (The server sees the address a report comes from, as any web
  server does; it uses it only as an in-memory rate-limit key, never stored or
  logged.)
- **Off:** `telemetry=False`, `"telemetry": false` in your defaults file,
  `CAMOUWOLF_TELEMETRY=0`, or `DO_NOT_TRACK=1`.

A failure in telemetry never fails a launch or a page.

### Differences from Camoucat

| Camoucat | Camouwolf |
|---|---|
| `firefox_user_prefs` | Raises `NotImplementedError`; use `args`, or `chromium_prefs` with a persistent context. |
| `ff_version` | Raises `NotImplementedError`; use `chrome_version`. |
| `fingerprint_preset=True` picks a bundled Firefox preset | Raises `ValueError`: no Chrome presets are bundled. A preset dict works. |
| `cpu` | As in Camoucat, except that a Linux identity has no `arm` CPU: fpgen records no Chrome on Linux ARM. |
| `showcursor` draws the pointer | `show_cursor` shows where clicks land, not where the pointer is: Chromium's DevTools click visualization. |
| `memorysaver` | Not ported: Camoucat removed it. |
| `main_world_eval` | Accepted, nothing to enable: Playwright evaluates in the main world on Chromium, and an isolated-world `evaluate` is not available. |
| `addons` take `.xpi`-style extracted Firefox addons; uBlock Origin is bundled | Unpacked Chrome extensions; uBlock Origin Lite, installed by `camouwolf fetch`. |
| `NewContext()` draws an identity per context | The same, on the browser's OS, screen, window and core count. `preset`, `ff_version` and `chrome_version` raise `NotImplementedError`: every context runs the browser's own build. |
| SOCKS5 proxy authentication | Supported (RFC 1929), for page traffic and WebRTC's UDP relay. A per-context `proxy` takes no SOCKS5 password. |
| Xvfb screen `1x1` | The identity's screen in device pixels (screen × `devicePixelRatio`): the browser's real window renders at that ratio. `CAMOUWOLF_VIRTUAL_DISPLAY_SIZE` fixes the size instead, and the screen is then kept within it. |

## CLI

```
camouwolf fetch [version]     install the browser, BrowserForge data, GeoIP data, default addon
camouwolf sync                refresh the list of available releases
camouwolf set [specifier]     choose a channel or pin a build (--geoip for the GeoIP source)
camouwolf defaults            copy camouwolf.defaults.json to edit your own defaults; print its path
camouwolf active | list | remove | version | path
camouwolf test [url]          open a browser with the Playwright inspector
camouwolf server              launch a Playwright server and print its endpoint
camouwolf gpu-setup | gpu-xorg-config [gpu]
```

A client that connects to `camouwolf server` gets Playwright's context defaults;
pass `no_viewport=True` to `new_context()` there.

## Tests

From the root of [camoucore](https://github.com/CamouBrowser/camoucore), with
`python` installed editable (its README):

```bash
cd python && xvfb-run -a python -m pytest camouwolf/tests -q
```

Without the wrapper installed, `python -m camoucore.camouwolf <command>` is the
CLI.

## License

MIT. Derived from the Camoufox Python launcher by daijro and the Camoucat
contributors; see [LICENSE](https://github.com/CamouBrowser/camoucore/blob/main/python/LICENSE).
