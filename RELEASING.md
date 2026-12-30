# Releasing

One package is released on each registry, PyPI `camoucore` and npm
`camoucore`. It holds the core, every launcher (`camoucore.camoucat`,
`camoucore.camouwolf`; npm `camoucore/camoucat`, `camoucore/camouwolf`), each
launcher under its old names (`camoucore.camoufox`, npm `camoucore/camoufox`:
Camoucat was Camoufox) and, on npm, the MCP server (`camoucore/mcp`).

The launchers' public names, `camoucat`, `camoufox` and `camouwolf` (the
import packages, the CLIs, the PyPI and npm packages), belong to the browser
repositories (daijro/camoucat publishes both `camoucat` and `camoufox`,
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
then the wrapper that pairs them. A change that needs both is developed as two
pull requests that test against each other; "A paired change" below has the
order they land in.

## A paired change

A change that spans a launcher and its browser is one pull request here and one
in the browser repository. Each names the other in a file, and its CI then
tests against the other's head:

| File | Holds | Its CI then |
|---|---|---|
| `ci/driver-ref`, in the browser repository | The camoucore branch while its pull request is open; a full commit once it is on `main` | Installs that camoucore instead of the release its wrapper pins |
| `python/<launcher>/browser-ref`, here | `pull/<number>` in the launcher's Official repository (`repos.yml`), or a full commit of it | Runs the integration job on the build that repository's CI uploaded for it, instead of the newest release |

Both files hold one ref; lines starting with `#` are comments, and a missing
or empty file is the default. What a `browser-ref` may name:

- **A build made from trusted code.** The build is executed, so it is taken
  only from a run GitHub records as made from the Official repository's own
  branches, or from a fork whose owner
  [`.github/browser-fork-owners`](.github/browser-fork-owners) lists.
- **A build that is still there.** The browser repositories keep a build for a
  few days (daijro/camoucat: three). A missing, unfinished or expired one fails the
  integration job with what to do; it never tests the release instead.
- **On a pull request only.** `main` and a release are tested on, and stamped
  with, browser releases: CI fails a push to `main` or a tag while a
  `browser-ref` is set.

The order, which `scripts/pair.py <browser PR> <camoucore PR>` walks: it checks
where the pair stands and prints the next step. With `--apply` it performs a
step inside a CamouBrowser repository (a ref edit, a CI re-run, a merge); a step
in another repository is printed for its maintainer, and releases are never cut
by it.

1. **Open both.** The browser pull request sets `ci/driver-ref` to the camoucore
   branch; the camoucore pull request sets `python/<launcher>/browser-ref` to
   `pull/<number>`. The camoucore branch is in this repository, not a fork: the
   browser's CI checks it out from here. Work until both are green, each on
   the other's current head.
2. **Pin the browser side.** Write the camoucore pull request's head commit to
   `ci/driver-ref`, and re-run the camoucore pull request's CI on the build of
   that new browser head. From here on, do not force-push the camoucore branch:
   the browser's `main` is about to name that commit, which GitHub keeps for
   as long as the pull request exists.
3. **Merge the browser pull request.** Its `main` is green whatever happens to
   the camoucore branch, because it names a commit.
4. **Release the browser.** While `ci/driver-ref` is set, its release publishes
   the browser without a wrapper.
5. **Delete `browser-ref`, then merge the camoucore pull request.** Its CI now
   tests the release from step 4, as `main` will.
6. **Release camoucore** ("Steps" below).
7. **In the browser repository, empty `ci/driver-ref` and pin the wrapper to
   that camoucore**, in one pull request. Its next release publishes the
   wrapper.

So camoucore's `main` never holds a ref, and the browser's holds only a commit,
from step 3 to step 7. If the camoucore pull request's CI must run between
steps 3 and 5 after the pull request's build has expired, write the browser's
merge commit to `browser-ref`: its `main` run uploads a build too.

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
     browser release (a set `browser-ref` fails it: "A paired change");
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

In the browser repository each package has a folder of its own,
`packages/<launcher>/pypi` and `packages/<launcher>/npm`, which its
`ci/_util.py` names for the shared checks (`Browser.pypi_dir`, `npm_dir`;
without them, the root and `npm/`).

### PyPI

- Depends on `camoucore` `==` exactly one release, with an extra
  `geoip = ["camoucore[geoip]"]` (`pip install -U "camoucat[geoip]"`), and for
  `camoucat` `pro = ["camoucore[pro]"]`, each at the same exact release.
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
  `browser-pin.json`. Its `sha256` maps each archive of that browser release to
  its digest. The launcher refuses to install the paired build without one, or
  when the download differs.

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
(Camoucat's is `camoufox`), and its browser repository publishes one wrapper
under each, which installs whatever the new name's latest release is, so that
what users installed and wrote keeps working. `camoucore.camoufox` is the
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

- It depends on `camoucat` from one release on, and on nothing else:
  `camoucat>=X.Y.Z` on PyPI, with the extras
  `geoip = ["camoucat[geoip]>=X.Y.Z"]` and `pro = ["camoucat[pro]>=X.Y.Z"]`, and `"camoucat": ">=X.Y.Z"` on npm.
  `camoucat` pins camoucore. So it is published once, not with every release,
  and has a version of its own.
- On npm it re-exports `camoucat` and runs `camoucat`'s `cli.js`, the package
  it declares, and gives the rename warning itself.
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
