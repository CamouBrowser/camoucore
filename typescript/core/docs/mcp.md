# The MCP server (`camoucore/mcp`)

An [MCP](https://modelcontextprotocol.io) server that lets an agent drive a
Camoucat or Camouwolf browser. The agent reads each page as an accessibility
tree with a ref on every element and acts on those refs; input goes through
the launcher's `humanize` engines, so it moves, types and scrolls like a
person. It types passwords and one-time codes it is never shown, and hands
the window to the person at the keyboard for anything else it must not do
itself, such as a payment.

## Running it

Each launcher's CLI runs the server for its own browser as `<launcher> mcp`,
so the browser repository's npm package is all it takes, with the browser
installed:

```bash
npx -y camouwolf fetch
npx -y camouwolf mcp
```

`npx camoucat mcp` drives Camoucat the same way. A launcher of your own is
served with `serve()` from `camoucore/mcp`, given a module that exports
`PRODUCT` and `NewBrowser`.

In Claude Code:

```bash
claude mcp add camouwolf -- npx -y camouwolf mcp
```

Any other MCP client takes the same command:

```json
{
  "mcpServers": {
    "camouwolf": {
      "command": "npx",
      "args": ["-y", "camouwolf", "mcp"]
    }
  }
}
```

The launcher reads its usual environment, so `CAMOUWOLF_EXECUTABLE_PATH` points
the server at a build of your own. Node.js 20 or newer.

## Tools

| Tool | What it does |
|---|---|
| `session_open { os?, i_know_what_im_doing?, visible?, humanize?, passthrough?, profile? }` | Launches one browser with a fresh identity. `os` defaults to this machine's; a standard build refuses another one, whose fingerprint leaks, unless `i_know_what_im_doing` is true, and a Pro build also renders Windows on Linux. `visible` opens a window a person can take over; `humanize` defaults to true. `passthrough` launches with this machine's own fingerprint instead, on a launcher that exports `PASSTHROUGH` (camoucat and camouwolf from camoucore 0.9.1). `profile` runs on a copy of [your own profile](#your-own-profile). With `--live-view`, the result has the session's [`live_view`](#live-view) URL. |
| `navigate { session_id, url }` | http and https only. |
| `snapshot { session_id, ref?, depth?, find? }` | The accessibility tree with refs. Refs last until the page changes URL; a ref whose node the page has redrawn since (a re-render, a list that redraws its options under the pointer) is found again by its role and name, and one that is truly gone is refused at once, asking for a new snapshot. On a large page, read only what you need: `ref` is one element's subtree, `depth` stops that many levels down, and `find` keeps the lines containing its text (ignoring case) under their named ancestors. `find` searches the redacted tree, so it cannot test for a secret. Without `ref`, `frames` lists the page's frames with their boxes in viewport CSS pixels, including frames the tree cannot reach into. |
| `click`, `hover { session_id, ref }` | |
| `click_at { session_id, x, y }` | Clicks a point of the viewport, in CSS pixels, through the same humanized pointer: for what has no ref, such as a point on a canvas or a map, or a widget inside a closed shadow root, which Camoucat's snapshot cannot reach; camouwolf's, Chromium's, can. For a widget in a frame, `snapshot`'s `frames` gives the point. A point outside the viewport is refused. A captcha is still a `hand_off`. |
| `type { session_id, ref, text, submit? }` | Key by key; `submit` presses Enter. |
| `type_secret { session_id, ref, name, submit? }` | Types a [secret](#secrets) by name. Only when secrets are configured. |
| `fill_saved_login { session_id, ref, username? }` | Has the browser fill a login form from [your saved logins](#saved-logins). Only with `--profile`, in a `profile: true` session. |
| `fill_vault_login { session_id, ref, username?, field?, submit? }` | Signs in with a login from [your password manager](#password-managers): username, password, or one-time code. Only with `--password-manager`. |
| `select_option { session_id, ref, options }` | Chooses options in a `<select>` by label or value. |
| `press_key { session_id, key }` | A key or chord on the focused element: `Enter`, `Escape`, `Control+a`. |
| `go_back { session_id }` | One page back in the tab's history. |
| `tabs`, `switch_tab { session_id, index, close? }` | Lists the session's tabs, those a [profile](#your-own-profile) opened with included, and moves to one (closing the current one with `close`). |
| `scroll { session_id, ref, delta_y? }` | Into view, then a wheel of `delta_y` pixels. |
| `screenshot { session_id }` | A PNG of the viewport, refused while the page holds a secret or a password (see [Secrets](#secrets)), and when it navigated while it was taken. |
| `upload_file { session_id, ref, files }` | Attaches files [from the uploads directory](#uploads), by name, to a file input or to the button that opens a file picker. Only with `--uploads`. |
| `hand_off { session_id, reason }` | Brings a visible session's window to the front. The agent stops and waits for the person. |
| `session_close { session_id }` | Closes the browser. |

One session is one browser and one identity: sessions never share cookies or a
fingerprint. Closing the client closes every browser it opened.

`click`, `click_at`, `type`, `type_secret`, `select_option` and `press_key`
wait for a navigation they start (a link, a form sent with Enter). A humanized
click is moves and presses, which do not wait as Playwright's own click does,
so the server gives the browser half a second after each to begin one, as
Playwright's MCP server does. The browser reports a navigation as it begins,
before its request goes out, which a slow proxy lookup can hold back for
seconds. One that began gets up to 10 seconds to commit and 10 more to load;
one that ends without a page (a 204, a download, a failure) is waited for only
until it ends. The page the next call reads, and the `url` that `click`,
`click_at`, `type` and `press_key` answer with, are then where the action led.

A click or key that closes its own tab, such as a popup's last button, is a
success: the answer says so in `tab_closed`, names the tab the tools act on now,
and gives that tab's `url`.

## Secrets

Passwords and one-time codes go in a JSON file that only you can read, scoped
to the sites they belong to, after browser-use's `sensitive_data`:

```json
{
  "https://accounts.example.com": {
    "email": "me@example.com",
    "password": "correct horse battery staple",
    "otp": { "totp": "JBSWY3DPEHPK3PXP" }
  },
  "*.example.org": { "password": "another one" }
}
```

```bash
chmod 600 ~/.config/camoucore-mcp/secrets.json
claude mcp add camouwolf -- npx -y camouwolf mcp \
  --secrets ~/.config/camoucore-mcp/secrets.json
```

- **The agent sees names, never values.** The server's instructions list each
  pattern and its names, and `snapshot` lists those usable on the current page.
  `type_secret` types the value key by key, like `type`.
- **A secret is typed only on its site.** The check is on the URL of the frame
  the field is in, so a login form in a third-party iframe on the right page is
  refused. A pattern is `[scheme://][*.]host[:port][/path]`: the scheme is
  `https` unless it says `http` or `http*` (both), `*.` adds subdomains, and a
  path may end in `*`. Every secret has a pattern; there is no secret for any
  site.
- **Values are redacted from everything the server returns** (but not one under
  4 characters, see below): snapshots, page
  titles, URLs and errors, as `<secret:name>`, including their HTML, JSON, URL,
  base64 and hex encodings and any change of case. A snapshot holds every
  field's value, masked or not, so this is what keeps a typed password out of
  the conversation.
- **Pixels cannot be redacted,** so `screenshot` is refused, and the
  [live view](#live-view) shows nothing new, while a secret, or a password the
  session has seen in a password field, could be read off the page: in another
  field (where a "show password" button puts it) or in what the page draws as
  text (its text, a placeholder, an image's alt text), in any frame or open
  shadow root. Nor while one is going in where it shows, by `type_secret`,
  `fill_saved_login` or a `type` whose text holds one: a field holding part of a
  value matches none of these. A password field draws dots, so the live view
  shows a login as it is filled in; `screenshot`, which the agent reads, is
  refused while one holds a password. The page is checked
  before and after each capture, and a capture across a navigation or an entry
  is dropped. The check reads the page through Playwright's own queries rather
  than an aria snapshot, since each aria snapshot replaces the refs the agent
  acts by. So a secret in an attribute the page does not draw, such as an
  `aria-label` or a `title`, does not hide it, and neither does one drawn some
  other way, as an image or on a canvas.
- **One-time codes:** `{ "totp": "<base32 seed>" }` types the current 6-digit
  code (RFC 6238, SHA-1, 30 seconds), the seed an authenticator app is set up
  with. The seed is never typed or shown, and each code typed is then kept out
  of results and pixels like any other value until the end of the second
  30-second step after its own. A verifier takes a code at most one step late,
  so by then it opens nothing.
- The file is refused if anyone but its owner can read it.
- A value under 4 characters, such as a username `dev`, is typed but not
  redacted from anything the server returns, and does not hide the page's
  pixels, since redacting it would mangle ordinary text ("developer",
  `dev.example.com`). The server notes each one on stderr at start. Keep
  passwords longer than that. A password that short, once read from a password
  field, does hide the pixels while another field holds exactly it. An empty
  value, or a TOTP seed under 4 characters, is refused.

What this does not cover: the browser's own memory, and anything you paste into
the chat yourself. A secret you have not configured, or a payment, is still a
`hand_off`.

## Your own profile

`--profile <dir>` lets `session_open { profile: true }` start a browser signed
in wherever you are, from your own browser's profile directory (Firefox's is
under `~/.mozilla/firefox/`, or `~/snap/firefox/common/.mozilla/firefox/` for
the snap; `about:profiles` shows it):

```bash
npx camoucat mcp --profile ~/.mozilla/firefox/abcd1234.default-release
```

- **Each session runs on a private copy,** made when it opens and deleted when
  it closes. The browser writes to its profile, Playwright's prefs included, so
  the original is never launched, and nothing the session does is saved back.
  Your own browser can stay open.
- **The copy runs without the profile's extensions.** Firefox names each
  add-on by its absolute path in the original profile, so a copy would run
  them from there; and a password manager's extension, locked in a session no
  one unlocks, takes the focus from the browser's login dropdown. Sign in from
  the manager with [`--password-manager`](#password-managers) instead.
- **Sites open at 100% zoom.** A Firefox copy leaves out `content-prefs.sqlite`,
  where the profile keeps each site's zoom: Playwright's mouse misses its
  target on a zoomed page, so a site you zoomed would take no clicks.
- **The copy gets the settings the browser needs to start,** appended to its
  `user.js` so they win over the profile's own: a Firefox profile that saved
  `browser.dom.window.dump.enabled` off would otherwise hang every launch.
- **The agent gets your signed-in sessions,** for every site the profile is
  signed in to. Pair it with `--allowed-domains` to keep it to the ones the task
  needs.
- **Use `passthrough` with it.** Sites know that profile with this machine's
  fingerprint; a drawn one on the same cookies is a mismatch they can see.
- The profile must be the launcher's engine: a Firefox profile for camoucat,
  a Chromium one for camouwolf.

### Saved logins

In a profile session, `fill_saved_login` signs in with the logins the profile
saved, through the browser's own password manager: it clicks the field the
ref names (the username field, or the password field of a form without one)
and picks a login from the browser's login dropdown. The password goes from
the browser into the page; the agent never sees it, and the person never
types or pastes it.

- **`username` picks one of several logins** for the site, ignoring case;
  without it the first is filled. The result names the username filled and
  how many logins the site has, so the agent can ask for another.
- **Logins are matched to the origin of the field's frame**, as the browser
  matches them. Where the profile saved none, the tool says so and presses
  nothing, so `hand_off` lets the person sign in.
- **The password stays out of everything the agent is shown.** Every value a
  password field of the session has held, filled or typed by a person during a
  `hand_off`, is redacted from every result, in the same encoded forms as a
  secret, and a screenshot is refused while a password field holds one.
- **The copy's password manager is set to fill only when asked**
  (`signon.autofillForms` off, the manager itself on), and its dropdown to
  list logins only, without the rows for generated passwords, email masks or
  importing.
- It needs a browser release of 159 or later; the dropdown of 158 releases fills
  nothing, and the tool says so.

## Password managers

`--password-manager` signs in from the manager you already use, through its
own command-line tool, with `fill_vault_login`:

```bash
npx camoucat mcp --password-manager 1password    # the 1Password CLI, unlocked by its app
npx camoucat mcp --password-manager bitwarden    # bw, with the BW_SESSION `bw unlock` prints
npx camoucat mcp --password-manager exec:~/bin/my-vault
```

- **The agent names a field; the server types the login.** The username,
  password and one-time code go from the manager's CLI into the page inside
  the server process. The password and code are then hidden from every result
  as `<hidden password>`, and a screenshot is refused while a field holds one.
- **Logins are matched to the field's frame,** as the managers' extensions
  match them: the saved site's host or a subdomain of it, on https (or http
  for a login saved for http), on its port when it names one. A saved site
  without a scheme is https.
- **No guessing between accounts.** With several logins for the site and no
  `username`, it fills nothing and lists their usernames.
- **One field or the whole form.** From the username field it types the
  username, and the password into the frame's visible password field; a
  sign-in that asks for the password on its next page says so, and the agent
  calls it again with `field: "password"` there. `field: "otp"` types the
  login's current one-time code.
- **A locked manager says how to unlock it.** The 1Password CLI asks its app
  to unlock (Settings > Developer > Integrate with 1Password CLI), so the
  first fill may wait for you to approve it. A failure repeats only what the
  CLI printed to stderr, never its output.
- **Any other manager** is a program of your own: `<program> list` prints a
  JSON array of `{ "id", "username", "urls" }`, and `<program> get <id>`
  prints `{ "username", "password", "otp"? }`. For `pass`, a few lines of
  shell that list entries named after their sites and print the first line of
  each entry are enough.

## Uploads

`--uploads <dir>` is the one directory `upload_file` may attach files from.
Without it there is no `upload_file`, since a page could otherwise be sent any
file the server can read. A name that leads out of the directory, by `..`, an
absolute path or a link, is refused, and refused before it is looked at, so the
agent never learns what exists elsewhere.

```bash
npx camoucat mcp --uploads ~/agent-uploads
```

## Allowed domains

`--allowed-domains <pattern,...>` keeps the agent on those sites, with the same
patterns as secrets:

```bash
npx camouwolf mcp --allowed-domains "*.example.com,accounts.example.org"
```

`navigate` refuses any other URL, and a tab whose page goes elsewhere (a link,
a redirect, a script) is sent back to `about:blank`, with the tool call that
saw it refused. No tool result ever shows such a page. It is a guard for an
agent that a page may try to steer, not a network filter: the request that left
the allowed sites has already been sent, and a page's own images, scripts and
iframes may come from anywhere.

## Live view

`--live-view` serves each session as a page on this machine where a person can
watch it, a headless one included. Any browser can show it, such as the
browser panel of the client the agent runs in:

```bash
claude mcp add camoucat -- npx -y camoucat mcp --live-view
```

`session_open` returns the session's `live_view` URL. The agent can hand it to
the person, or open it in a panel they can see when they ask, and close that
panel when it closes the session: a page cannot close its own tab, so the view
left open says the session is closed.

- **Frames of the tab the tools act on**, up to four a second, and only while
  someone is watching. Each is the capture `screenshot` takes, as a JPEG in CSS
  pixels, sent only when the page changed: a frame like the last one shown
  reveals nothing new, so it is not sent, and of the checks only the password
  fields are read, so that a password in one that does not show is hidden once
  the page shows it as text. Nothing is added to the page, and the agent's
  refs are untouched. A page is shown as it loads, before its fonts have
  arrived; with `--live-view`, `screenshot` does not wait for them either.
  A page that does not respond for five seconds, because it crashed or hangs, is
  said not to be answering; one that only stays the same is not.
- **The page's URL above them**, as the tools show it, secrets and passwords
  hidden. It changes with the first frame of the new page, not before it.
- **Nothing new while a secret or a password could be read off the page**
  (under [Secrets](#secrets)), or while it is off the
  [allowed domains](#allowed-domains). A password in its own field is dots, as
  in any browser, and hides nothing, unless the page turns that field to text
  while a secret goes in. A viewer that was watching fades the last frame it
  showed, which was taken before, and says why; one that arrives meanwhile is
  told only why, since that frame may show a value the session has since
  learned is a password. An agent that can read the panel would
  otherwise see what `type_secret` hides.
- **The agent's pointer and its clicks**, where a humanized session's pointer
  is, read about thirty times a second, with a ring where each click lands. It
  shows while the page is hidden too: it is the agent's own input, not the
  page. A session with `humanize: false` has no pointer to show.
- **The checks run in the page's process**, so they take at most a quarter of
  the time: on a page that is slow to read, such as a long article with
  secrets configured, frames come less often instead. One slow look alone, as
  while a page starts, delays only itself.
- **It is served on 127.0.0.1, on a port the system picks, under a random
  token.** It answers only the session's page and its `/events` stream; any
  other path, or a `Host` other than `127.0.0.1` or `localhost` on that port,
  gets a 404. It is off by default because it opens a port, and a page can
  find an open port by probing localhost.
- **It is read-only.** Input stays with the agent's tools and `hand_off`.

