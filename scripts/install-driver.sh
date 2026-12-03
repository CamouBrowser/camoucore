#!/usr/bin/env bash
# Install camoucore from this checkout, the way the published package installs,
# and check that one launcher in it imports: what a browser repository's CI
# runs when its ci/driver-ref names a camoucore ref instead of the latest
# release.
#
#   scripts/install-driver.sh <launcher> <python-venv-dir> <npm-target-dir> [python-extras]
#
#   launcher         a launcher in camoucore (camoufox, camouwolf): the one
#                    whose import, camoucore.<launcher> and camoucore/<launcher>,
#                    is checked
#   python-venv-dir  a virtualenv; created when it does not exist. camoucore is
#                    pip-installed into it (not editable).
#   npm-target-dir   typescript is built, packed, and the tarball
#                    npm-installed here (a package.json is created when there
#                    is none). "-" or "" skips the npm half; so does a machine
#                    without node, with a warning, since a Python-only job has
#                    nothing to run it with.
#   python-extras    optional, e.g. "geoip".
#
# Needs python3 and, for the npm half, node >= 22.15 with pnpm or corepack.
set -euo pipefail

usage() { echo "usage: $0 <launcher> <python-venv-dir> <npm-target-dir> [python-extras]" >&2; exit 2; }
[ $# -ge 3 ] && [ $# -le 4 ] || usage
launcher=$1 venv=$2 npm_dir=$3 extras=${4:-}
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
[ -n "$launcher" ] && [ -f "$repo/python/$launcher/src/repos.yml" ] &&
	[ -f "$repo/typescript/$launcher/src/index.ts" ] || usage
[ -n "$venv" ] || usage
suffix=${extras:+[$extras]}

# ---- Python
if [ ! -x "$venv/bin/python" ]; then
	python3 -m venv "$venv"
fi
# --force-reinstall: a venv that already holds this version (from PyPI, say)
# would otherwise keep it.
"$venv/bin/python" -m pip install --quiet --upgrade pip
"$venv/bin/python" -m pip install --quiet --force-reinstall "$repo/python$suffix"
"$venv/bin/python" -c "
from importlib.metadata import version
import camoucore.$launcher
print('python: camoucore', version('camoucore'), 'installed, with camoucore.$launcher')
"

# ---- npm
if [ -z "$npm_dir" ] || [ "$npm_dir" = "-" ]; then
	echo "npm: skipped (no target directory)"
	exit 0
fi
if ! command -v node >/dev/null; then
	echo "::warning::install-driver: node is not on PATH, so the npm packages were not installed into $npm_dir"
	exit 0
fi
# The workspace's pnpm: another major rewrites the lockfile or refuses it.
PNPM_VERSION=10.33.4
pack=$(mktemp -d)
mkdir "$pack/tgz"
trap 'rm -rf "$pack"' EXIT
if [ "$(pnpm --version 2>/dev/null)" != "$PNPM_VERSION" ]; then
	# The workspace's lifecycle scripts call `pnpm` by name, so corepack's pnpm
	# goes on PATH, not only into this script's own commands: a runner with Node
	# and no pnpm (setup-node alone) would otherwise fail in `prepare`.
	mkdir "$pack/bin"
	printf '#!/bin/sh\nexec corepack pnpm@%s "$@"\n' "$PNPM_VERSION" >"$pack/bin/pnpm"
	chmod +x "$pack/bin/pnpm"
	export PATH="$pack/bin:$PATH"
fi
pnpm=(pnpm)
mkdir -p "$npm_dir"
npm_dir=$(cd "$npm_dir" && pwd)

(
	cd "$repo"
	# The workspace's own install; its lifecycle script builds the package.
	# Not --reporter=silent: it hides the error too. confirmModulesPurge=false: without
	# a TTY pnpm aborts a reinstall that replaces node_modules instead of asking.
	"${pnpm[@]}" install --frozen-lockfile --reporter=append-only --config.confirmModulesPurge=false
	cd typescript
	"${pnpm[@]}" run build
	"${pnpm[@]}" pack --pack-destination "$pack/tgz" >/dev/null
)

[ -f "$npm_dir/package.json" ] || echo '{"name":"driver-under-test","private":true,"type":"module"}' >"$npm_dir/package.json"
(cd "$npm_dir" && npm install --no-audit --no-fund --silent "$pack"/tgz/*.tgz)
(cd "$npm_dir" && node --input-type=module -e "
	const m = await import('camoucore/$launcher');
	if (typeof m.launchOptions !== 'function') throw new Error('camoucore/$launcher has no launchOptions');
	const { createRequire } = await import('node:module');
	const v = createRequire(import.meta.url)('camoucore/package.json').version;
	console.log('npm: camoucore', v, 'installed in $npm_dir, with camoucore/$launcher');
")
