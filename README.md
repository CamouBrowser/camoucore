# CamouCore

The browser drivers of the Camou browsers, as one package per registry:
**camoucore** on PyPI and npm. It holds the browser-independent core, the
launchers built on it, and, on npm, an MCP server.

| Python | npm | What it is |
|---|---|---|
| `camoucore` | `camoucore` | The core: product and engine, locales, GeoIP, proxies, the BrowserForge data distribution, virtual displays, passthrough, the defaults file, telemetry. [Its README](python/README.md) lists the modules. |
| `camoucore.camoucat` | `camoucore/camoucat` | The launcher for Camoucat (formerly Camoufox), an anti-detect Firefox. [Its reference](python/camoucat/docs/README.md) lists every launch option; [the npm one](typescript/camoucat/docs/README.md) covers the TypeScript API. |
| `camoucore.camoufox` | `camoucore/camoufox` | Camoucat under its old name: the same modules, not a copy, with a warning naming `camoucat`. |
| `camoucore.camouwolf` | `camoucore/camouwolf` | The launcher for Camouwolf, an anti-detect Chromium. [Its reference](python/camouwolf/docs/README.md) covers every launch option. |
| | `camoucore/mcp` | An MCP server that lets an agent drive a launcher's browser, run as `npx camoucat mcp`. [Its README](typescript/core/docs/mcp.md) shows how. |

The package is released at one version ([RELEASING.md](RELEASING.md)), tested
against each launcher's newest browser release and stamped with it. Users
install a launcher through its browser repository's package
(`pip install -U "camoucat[geoip]"`, `npm install camoucat playwright-core`),
a small wrapper that pins one camoucore release and the browser built with it,
so the import package and CLI are named after the launcher
([RELEASING.md](RELEASING.md), "The wrapper packages").
[AGENTS.md](AGENTS.md) has the rules for changing anything here.

## Camoucat telemetry consent

Camoucat's Python launcher now defaults to `telemetry=False`. Reporting requires
an explicit launch option or user default. Existing defaults files that contain
`"telemetry": true` remain enabled; change that value to `false` to opt out.
Reports exclude page contents and credentials, but their connection still
exposes network metadata to the receiver and does not inherit the browser's
proxy. See [telemetry](python/camoucat/docs/README.md#telemetry) for the payload,
routing, and environment opt-outs. This change does not alter Camouwolf's defaults.

## Issues

A bug in a launch option, the identity a launcher draws, or the Python or npm
API belongs here. A bug in what the browser itself reports, renders or leaks
belongs in that browser's repository
([camoucat](https://github.com/daijro/camoucat),
[camouwolf](https://github.com/CamouBrowser/camouwolf)).

## Development

Python 3.11 to 3.15, Node 20 or newer, pnpm 10 (`corepack enable`).

```bash
# Python: the package, editable; one pytest run per suite
python3 -m venv .venv
.venv/bin/pip install -r python/requirements-dev.txt -e 'python[geoip]'
cd python
for suite in core camoucat camouwolf; do
  xvfb-run -a ../.venv/bin/python -m pytest "$suite/tests" -q
done
cd ..

# TypeScript: one pnpm workspace, one package
pnpm install
cd typescript
pnpm typecheck && pnpm check && pnpm build && pnpm check:pack
CAMOUWOLF_PYTHON=../.venv/bin/python pnpm golden    # re-record camouwolf's committed goldens
# Every suite (core, camoucat, camouwolf, mcp), or one with pnpm test:<suite>.
# camoucat records its goldens from CAMOUCAT_PYTHON on every run.
CAMOUCAT_PYTHON=$PWD/../.venv/bin/python WAYLAND_DISPLAY= xvfb-run -a pnpm test

# The MCP server against a real browser: CAMOUCORE_MCP_LAUNCHER=camouwolf and
# CAMOUWOLF_EXECUTABLE_PATH run its real-browser test
pnpm test:mcp
```

No test downloads a browser: point `<LAUNCHER>_EXECUTABLE_PATH` at one.
`python3 scripts/set-version.py --check` and `scripts/check-test-inputs.sh` are
CI's static checks.
