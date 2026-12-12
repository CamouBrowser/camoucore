# Releasing

One package is released on each registry, PyPI `camoucore` and npm
`camoucore`. It holds the core, every launcher (`camoucore.camoufox`,
`camoucore.camouwolf`; npm `camoucore/camoufox`, `camoucore/camouwolf`), each
launcher's aliases (`camoucore.camoucat`, npm `camoucore/camoucat`: Camoufox
under the name it is moving to) and, on npm, the MCP server (`camoucore/mcp`).

The launchers' public names, `camoufox`, `camoucat` and `camouwolf` (the
import packages, the CLIs, the PyPI and npm packages), belong to the browser
repositories (daijro/camoufox publishes both `camoufox` and `camoucat`,
CamouBrowser/camouwolf `camouwolf`). Each name is a small wrapper package that
depends on exactly one `camoucore` release and ships the browser pin; "The
wrapper packages" below says what it contains.

## The browser ships first

A release is tested against each launcher's newest browser release, and each
launcher's own `browser-pin.json` inside camoucore is stamped with it. The pin
that wins, though, is the browser repository's: its wrapper ships
`<launcher>_pin/browser-pin.json` (Python: the `<launcher>_pin` package; npm:
`<launcher>/<launcher>_pin/browser-pin.json`, exported at that subpath), and
the launcher reads it whenever the wrapper is installed. The stamped pin is the
fallback for camoucore installed on its own: the browser camoucore's CI tested
it with. So release a browser change first, then the camoucore that needs it,
then the wrapper that pairs them. A browser repository whose CI must test an
unreleased camoucore points its `ci/driver-ref` at a camoucore ref until it
ships.

## Steps

1. On `main`, with CI green:

   ```bash
   python3 scripts/set-version.py 0.6.0      # or 0.6.1-beta.1 (PyPI gets 0.6.1b1)
   pnpm install                              # refreshes the lockfile, if it changes
   git commit -am "Release 0.6.0"
   git tag v0.6.0
   git push origin main v0.6.0
   ```

2. The tag runs `.github/workflows/release.yml`:
   - the whole of `tests.yml`, including each launcher against its newest
     browser release;
   - checks that the tag is the version the package carries;
   - stamps each launcher's fallback `browser-pin.json` with the browser it
     was tested on (into the built package only; the repository keeps `{}`);
   - builds the Python sdist and wheel and the npm tarball and attests their
     build provenance;
   - publishes to PyPI (environment `pypi`), then to npm (environment `npm`,
     with `--provenance`; a prerelease goes to the `next` dist-tag).

   A version already on a registry is skipped, so a failed release is fixed by
   re-running the workflow, not by a new tag.

## Trusted publishers

Publishing uses OIDC trusted publishing; there are no tokens. The package
needs a trusted publisher for this repository, workflow `release.yml`:

| Registry | Package | Environment |
|---|---|---|
| PyPI | `camoucore` | `pypi` |
| npm | `camoucore` | `npm` |

The repository's `pypi` and `npm` environments should allow only `v*` tags.

## The wrapper packages

A browser repository's `<launcher>` package (PyPI and npm) is the launcher
under its own name. It carries no launcher code: everything resolves to the
one copy in camoucore, so `import camoufox.sync_api` and
`camoucore.camoufox.sync_api` are the same module object.
`python/<launcher>/tests/test_wrapper_contract.py` builds this wrapper from this
section and checks it; a browser repository's `ci/check_wrapper.py` checks an
install of it.

A launcher's alias (its `Product.aliases`) gets a wrapper of its own, built
the same way with the alias in place of `<launcher>`: the camoufox browser
repository publishes `camoucat` beside `camoufox`, at the same version and
with the same pin. `camoucore.camoucat` is the launcher under that name
(`camoucore.launcher.alias`; on npm, package.json exports `camoucore/camoucat`
from camoufox's own files), so `import camoucat.sync_api` is
`camoucore.camoufox.sync_api`, and the launcher reads the pin from
`camoucat_pin` when that is the wrapper installed. Its command has its own
file, `camoucore.camoucat.__main__` and `camoucore/camoucat/cli.js`, so
`camoucat mcp` names itself.

### PyPI

- Depends on `camoucore` `==` exactly one release, with an extra
  `geoip = ["camoucore[geoip]"]` (`pip install -U "camoufox[geoip]"`).
- `<launcher>/__init__.py` is
  [`browser-ci/src/camou_browser_ci/wrapper-init.py`](browser-ci/src/camou_browser_ci/wrapper-init.py),
  byte for byte: the same file in every browser repository, which their
  `ci/check_no_driver.py` holds to the copy at their `ci/browser-ci-ref`. It
  re-exports camoucore.<launcher>, and resolves every `<launcher>.<module>`
  to camoucore.<launcher>.<module>, the same module object, so a module
  camoucore adds needs nothing in the wrapper. It never aliases the package
  itself (`sys.modules["camoufox"] = ...`): Python would then load each
  `camoufox.<module>` a second time from camoucore's files, as a separate
  module with its own state.
- `<launcher>/__main__.py`, for `python -m camoufox`:

  ```python
  from camoucore.camoufox.__main__ import cli

  if __name__ == "__main__":
      cli()
  ```

- The console script `camoufox = "camoucore.camoufox.__main__:cli"`.
- The pin: a `<launcher>_pin` package (an empty `__init__.py`) holding
  `browser-pin.json`.

### npm

- Depends on `camoucore` at exactly one version; `playwright-core` stays a
  peer dependency (`npm install camoufox playwright-core`).
- `index.js` (and its `.d.ts`): `export * from "camoucore/camoufox";`
- The bin `camoufox`, a file holding `import "camoucore/camoufox/cli.js";`.
  It runs the CLI, and `camoufox mcp ...` serves the browser over MCP
  (`npx camoufox mcp`); see `typescript/core/docs/mcp.md`.
- `camoufox_pin/browser-pin.json`, exported at
  `"./camoufox_pin/browser-pin.json"`.

## Adding a launcher

AGENTS.md, "Adding a launcher", lists the code side. Releasing needs nothing
new: the launcher ships inside `camoucore`. Its browser repository publishes
the wrapper above.
