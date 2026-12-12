# Releasing

One package is released on each registry, PyPI `camoucore` and npm
`camoucore`. It holds the core, every launcher (`camoucore.camoucat`,
`camoucore.camouwolf`; npm `camoucore/camoucat`, `camoucore/camouwolf`), each
launcher under its old names (`camoucore.camoufox`, npm `camoucore/camoufox`:
Camoucat was Camoufox) and, on npm, the MCP server (`camoucore/mcp`).

The launchers' public names, `camoucat`, `camoufox` and `camouwolf` (the
import packages, the CLIs, the PyPI and npm packages), belong to the browser
repositories (daijro/camoufox publishes both `camoucat` and `camoufox`,
CamouBrowser/camouwolf `camouwolf`). Each name is a small wrapper package;
"The wrapper packages" below says what it contains.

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
one copy in camoucore, so `import camoucat.sync_api` and
`camoucore.camoucat.sync_api` are the same module object.
`python/<launcher>/tests/test_wrapper_contract.py` builds this wrapper from this
section and checks it; a browser repository's `ci/check_wrapper.py` checks an
install of it.

### PyPI

- Depends on `camoucore` `==` exactly one release, with an extra
  `geoip = ["camoucore[geoip]"]` (`pip install -U "camoucat[geoip]"`).
- `<launcher>/__init__.py` is
  [`browser-ci/src/camou_browser_ci/wrapper-init.py`](browser-ci/src/camou_browser_ci/wrapper-init.py),
  byte for byte: the same file in every browser repository, which their
  `ci/check_no_driver.py` holds to the copy at their `ci/browser-ci-ref`. It
  re-exports camoucore.<launcher>, and resolves every `<launcher>.<module>`
  to camoucore.<launcher>.<module>, the same module object, so a module
  camoucore adds needs nothing in the wrapper. It never aliases the package
  itself (`sys.modules["camoucat"] = ...`): Python would then load each
  `camoucat.<module>` a second time from camoucore's files, as a separate
  module with its own state.
- `<launcher>/__main__.py`, for `python -m camoucat`:

  ```python
  from camoucore.camoucat.__main__ import cli

  if __name__ == "__main__":
      cli()
  ```

- The console script `camoucat = "camoucore.camoucat.__main__:cli"`.
- The pin: a `<launcher>_pin` package (an empty `__init__.py`) holding
  `browser-pin.json`.

### npm

- Depends on `camoucore` at exactly one version; `playwright-core` stays a
  peer dependency (`npm install camoucat playwright-core`).
- `index.js` (and its `.d.ts`): `export * from "camoucore/camoucat";`
- The bin `camoucat`, a file holding `import "camoucore/camoucat/cli.js";`.
  It runs the CLI, and `camoucat mcp ...` serves the browser over MCP
  (`npx camoucat mcp`); see `typescript/core/docs/mcp.md`.
- `camoucat_pin/browser-pin.json`, exported at
  `"./camoucat_pin/browser-pin.json"`, and `"./package.json"` exported too
  (`ci/check_wrapper.py` reads it).

### A launcher's old name

A launcher that was renamed lists its old names in `Product.aliases`
(Camoucat's is `camoufox`), and its browser repository keeps publishing a
wrapper under each, at the same version as the new name's, so that what
users installed and wrote keeps working. `camoucore.camoufox` is the
launcher under that name (`camoucore.launcher.alias`): every
`camoucore.camoufox.<module>` is `camoucore.camoucat.<module>`, the same
object, and on npm package.json exports `camoucore/camoufox/*.js` from
camoucat's own files. Only its entry point and its command are files of
their own (`__init__.py` and `__main__.py` in Python, `index.js` and `cli.js`
on npm), so that importing or running it warns once (Python: `FutureWarning`, npm: `DeprecationWarning`)
that Camoufox is now Camoucat, naming the `camoucat` package, and so that
`camoufox mcp` names itself.

The `camoufox` wrapper is built as above, with `camoufox` in place of
`<launcher>` (`import camoufox`, `python -m camoufox`, the `camoufox`
console script and bin), except:

- It depends on `camoucat` at exactly its own version, and on nothing else:
  `camoucat==X.Y.Z` on PyPI, with the extra `geoip = ["camoucat[geoip]"]`,
  and `"camoucat": "X.Y.Z"` on npm. `camoucat` pins camoucore.
- It ships no pin: `camoucat_pin`, from the wrapper it depends on, is the
  one the launcher reads. With wrappers for several of a launcher's names
  installed, the launcher reads the first of its names, the new one first,
  whose pin names a build.

What a user's machine has under the old name keeps working too: `CAMOUFOX_*`
environment variables are read when the `CAMOUCAT_*` one is not set; an
install and a defaults file in the `camoufox` folders keep being used until
the `camoucat` ones exist; and a browser build released under the old name
(`camoufox-<version>-<build>-<os>.<arch>.zip`, holding `camoufox-bin`,
`camoufox.exe` or `Camoufox.app`) is found, installed and launched
(`Product.aliases` in `python/core/src/product.py`).

## Adding a launcher

AGENTS.md, "Adding a launcher", lists the code side. Releasing needs nothing
new: the launcher ships inside `camoucore`. Its browser repository publishes
the wrapper above.
