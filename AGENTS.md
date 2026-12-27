# AGENTS.md

This repository holds the browser drivers as one package per registry,
**camoucore** on PyPI and npm: the core every launcher shares, the launchers
built on it (**camoucat**, formerly Camoufox, and **camouwolf**, `camoucore.<launcher>` in Python
and `camoucore/<launcher>` in npm), each in Python and TypeScript, plus an MCP
server that drives a launcher's browser (`camoucore/mcp`, run as
`<launcher> mcp`). The browsers themselves are built in their own
repositories; each publishes a small `<launcher>` wrapper package around its
launcher (RELEASING.md, "The wrapper packages"), and their CI installs the
drivers from here.

## Core rules

Every line of camoucore runs in every launcher, so:

- **Never name a launcher in core code.** Read it from the `Product` the caller
  passes: `product.name`, `product.env_var(...)`, `product.engine`. Messages are
  worded so they read correctly from any launcher.
- **Python and TypeScript are twins.** A change to one module lands in its
  twin in the same commit. Data files live once, in the Python package
  (`python/core/src/`, a launcher's in `python/<launcher>/src/`); the npm
  build copies them. The MCP server (`typescript/core/src/mcp/`) has no
  twin: it is a process, not a library, and a Python launcher's users run it
  the same way, with `npx <launcher> mcp`.
- **Engine differences live on `Engine`**, as data, not as branches on its name.
- **Move, don't copy.** Code goes into camoucore when more than one launcher
  carries it, and the launcher copies are deleted in the same change. A
  launcher-only test of core behaviour moves with it; a test that exercises the
  launcher's own modules stays in the launcher.
- **Shared data is shared on purpose.** The GeoIP cache and the fpgen model pin
  are one per machine, because fpgen keeps one model per environment.
- **One version for everything.** There is one package per registry, at one
  version (`scripts/set-version.py`); a browser repository's wrapper pins
  exactly one camoucore release.

## The browser ships first, then the driver

A driver release is tested against, and stamped with (`browser-pin.json`), each
launcher's newest browser release; the browser repository's own `<launcher>`
package, which pins one driver release, ships the pin that wins. So `main` and
every release are tested on browser releases only, and a driver change that
needs a browser change merges after that browser is released.

Until then the two are a **pair** of pull requests that test against each
other. The browser's `ci/driver-ref` names the camoucore branch, and its CI
installs that with `scripts/install-driver.sh`; here,
`python/<launcher>/browser-ref` names the browser's pull request (`pull/<n>`),
and the integration job runs the build that pull request's CI uploaded instead
of the release. A `browser-ref` lives on a pull request only: CI fails `main`
and a release that hold one, and fails, rather than test the release, when
the build is missing, expired, or from a fork `.github/browser-fork-owners`
does not list. RELEASING.md, "A paired change", has the order a pair lands in,
and `scripts/pair.py <browser PR> <camoucore PR>` prints the next step.

File a bug in the driver (launch options, identity drawing, the Python or npm
API) here; a bug in what the browser reports, renders or leaks goes to the
browser's repository.

## Launcher rules

- **Search before you write.** If something close exists in camoucore or the
  launcher, extend it. Copies drift, and an identity built from two drifting
  copies is detectable.
- **Less code; no band-aids.** A special case at the call site is a bug
  relocated, not fixed.
- **Fallbacks are a last resort.** They turn a loud failure into a silent wrong
  answer, and in an anti-detect browser a silent wrong answer is a fingerprint.
- **Check real data before inventing a value.** Every spoofed value is one a
  real device reports, taken from the recorded distributions (fpgen), not from
  memory.
- **Every config key has three ends**: a browser patch that reads it, an entry
  in the browser's `properties.json`, and a launcher that writes it. The
  launcher's copy of `properties.json` is the browser release's file
  (`scripts/browser-release.py check-schema`); change it in the browser first.
- **The browser repositories' settled decisions about driver code**
  (`ci/tribal-rules.yml` there) are tests here: `test_settled_rules.py` and
  `settled-rules.test.ts` in each launcher's tests. Do not reopen one without
  new evidence.
- **Comments say why**, in a sentence or two. **Documentation ships with the
  change** that made it true.

## Tests

- **Every bug gets a regression test**: see it fail, fix the bug, see it pass.
- **No flakes.** Never retry, loosen a threshold or skip a test to get green.
- **One suite per run.** Each part's tests are its own suite (`<part>/tests/`:
  `core`, one per launcher and, in npm, `mcp` in `core/tests/mcp/`). Python
  runs one suite per pytest invocation (`cd python && pytest camoucat/tests`),
  since each suite's helpers are imported by bare name, and needs this checkout
  installed (`pip install -e python`; `python/conftest.py` refuses another);
  npm runs them as vitest projects (`pnpm test:<suite>`, or `pnpm test` for all).
- **A missing prerequisite fails; it never passes as a skip.** In CI the
  suites fail on one unless `<PRODUCT>_TEST_ALLOW_MISSING` names it.
- **No test downloads a browser.** Point `<LAUNCHER>_EXECUTABLE_PATH` at one
  you have; CI's integration job fetches the release, rate-capped and cached.
- **Never open a browser window on a desktop.** Run suites under `xvfb-run -a`
  with `WAYLAND_DISPLAY=""`.
- **A TypeScript launcher matches its Python twin**: the Python launcher's
  output over fixed inputs is the golden the TypeScript tests are held to.
  camouwolf commits its goldens (`pnpm golden` re-records
  `typescript/camouwolf/tests/golden/`, and CI fails on a diff); camoucat
  records them afresh on every vitest run
  (`typescript/camoucat/tests/golden-setup.ts`, into the git-ignored
  `typescript/camoucat/tests/fixtures/`), from `CAMOUCAT_PYTHON`.

## Security

- **Nothing private goes in a file, commit message or pull request**: no
  credentials, machine paths or per-vector stealth-scan detail.
- **Publishing is OIDC trusted publishing** (RELEASING.md), never a token.
- **Least privilege** in workflows: `permissions:` per job, only what it needs.

## Layout

| Path | What it is |
|---|---|
| `python/` | PyPI `camoucore` (`pyproject.toml`). `core/` is the package `camoucore`, each `<launcher>/` the subpackage `camoucore.<launcher>` with its data files; each part has `src/` and `tests/`, a launcher also `docs/` and `scripts/`. |
| `typescript/` | npm `camoucore` (`package.json`). The same parts: `core/src/` (with `mcp/`, the MCP server), `<launcher>/src/` (`cli.ts` is the bin a wrapper runs), each with `tests/` and `docs/`, a launcher's `scripts/` (goldens, e2e); `scripts/` builds and checks the package. |
| `browser-ci/` | The browser repositories' shared CI pipeline (`camou_browser_ci`): not part of either package; see "The browsers' shared CI". |
| `scripts/` | `set-version.py`, `browser-release.py`, `pair.py`, `install-driver.sh`, `check-test-inputs.sh`, `smoke/`. |
| `.github/` | `tests.yml`, `release.yml`, the actions they share, and `browser-fork-owners`, the forks whose browser builds CI may run. |

The launchers' public names (`import camoucat`, the `camoucat` CLI and
packages) belong to the browser repositories' wrappers; inside camoucore a
launcher keeps its env vars, cache directory and `Product` name. A renamed
launcher lists its old names in `Product.aliases` (camoucat: `camoufox`), and
everything named after it still answers to them, the new name first:
`Product.getenv`, `cache_dir`, `config_dir` and the build's binary and app
bundle (`Pkgman.build_product`). For `cache_dir`, a folder holding an install
(`INSTALL_FLAG`) comes first, since the browser creates a cache folder under
its own, new name. Core code reads those through the Product,
never by spelling a name. `python/<alias>/src/` is the old name's package, its
`__init__` calling `camoucore.launcher.alias` and its `__main__` the
launcher's CLI; npm exports `camoucore/<alias>/*.js` from the launcher's
files, with an `index.ts` and a `cli.ts` of its own in `typescript/<alias>/src/`
that warn. No repos.yml, so it is not a launcher: it has no suite, and the
launcher's tests cover it (RELEASING.md, "A launcher's old name").

## The browsers' shared CI

The stages both browser repositories run the same way live once, in
`browser-ci/src/camou_browser_ci/`: the results files and the summary,
Playwright suite selection and setup, the pytest and JUnit plumbing, the sundial
stealth gate, the skiplist and shards, the wrapper checks
(`check_no_driver`, `check_wrapper`), and `pair`, which reads both sides' ref
files for a paired change and is also what `scripts/browser-release.py` and
`scripts/pair.py` here run on. A browser repository's `ci/_util.py`
registers its `Browser` (name, engine, hooks for what only it knows: where its
binary is, how its suite interpreter gets the launcher, how it opens sundial),
and its `ci/<stage>.py` files are entry points onto these modules.

It is not published. A browser repository fetches `browser-ci/` at the full
commit its `ci/browser-ci-ref` names (`ci/_bootstrap.py`, a byte-for-byte copy
of `bootstrap.py`), so a change here reaches it when that repository moves the
ref, in a pull request whose CI tests the change. Engine differences are data
on `Engine` in `config.py`. Tests: `pip install -e browser-ci[test]`, then
`pytest browser-ci/tests` once per engine (`BROWSER_CI_ENGINE=firefox` and
`chromium`), against a skeleton repository in `browser-ci/tests/repo/`.

## Adding a launcher

Everything is keyed by launcher name and finds the launchers as the parts of
`python/` with a `src/repos.yml`, so a new launcher is its two parts and a few
data entries:

1. Bring in `python/<name>/` and `typescript/<name>/`, each with `src/` and
   `tests/`, importing the core as `camoucore` in Python and relatively
   (`../../core/src/product.js`) in TypeScript. In `python/pyproject.toml`, add
   `camoucore.<name>` to the setuptools `packages` and `package-dir`. Give the
   TypeScript side a `cli.ts` bin like the others', and add `"./<name>"` and
   `"./<name>/*.js"` to the package.json `exports`, `<name>/src/**/*.ts` to
   `tsconfig.json`, and a `<name>` project to `vitest.config.ts`.
2. Its `repos.yml` has a `name: Official` entry naming its browser repository,
   whose releases carry `<name>-<version>-<build>-lin.x86_64.zip`.
3. In `scripts/browser-release.py`: an `EXECUTABLES` entry if the binary in that
   zip is not named `<name>`, a `SCHEMA` entry if the driver ships a copy of
   the browser's config schema, and a `BUILDS` entry naming the artifact its
   browser repository's CI uploads the Linux x86_64 build as.
4. If it commits goldens, give package.json a `golden:<name>` script that
   writes `typescript/<name>/tests/golden/`; CI runs it when present.
5. Read the browser repository's pin first: `browser_pin.py` and
   `browser-pin.ts` prefer `<name>_pin/browser-pin.json` from that
   repository's `<name>` wrapper (RELEASING.md, "The browser ships first").
6. Give it a `python/<name>/tests/test_wrapper_contract.py` like the others'
   (RELEASING.md, "The wrapper packages"), and delete the launcher's copies of
   anything camoucore now holds. Its browser repository's CI runs on
   `browser-ci/` with a `Browser` of its own ("The browsers' shared CI").

CI's matrices, the integration job, the release, `check:pack` and
`install-driver.sh` then include it with no further change.
