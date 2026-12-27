#!/bin/bash
# Launch the installed drivers on a machine with no internet: only visiting a
# site needs it.
#
#     <LAUNCHER>_EXECUTABLE_PATH=<browser> scripts/smoke/offline.sh <launcher> <venv> <npm dir>
#
# Twice, each in a network namespace of its own: `none`, where the internet is
# unreachable, and `silent`, where packets go out and nothing answers, DNS
# included, so whatever waits on the network hangs. The home directory is empty
# and the browser's own directory read-only, as a package manager installs it.
# offline.py and offline.mjs check that the network is off before they launch.
# Needs Linux and root (sudo).
set -euo pipefail

if [ "${4:-}" != inside ]; then
  smoke=$(cd "$(dirname "$0")" && pwd)
  for network in none silent; do
    sudo --preserve-env unshare --net --mount "$smoke/offline.sh" "$1" "$(realpath "$2")" "$(realpath "$3")" inside \
      "$network" "$(id -u)" "$(id -g)" "$(command -v node)"
  done
  exit
fi

launcher=$1 venv=$2 npm=$3 network=$5 uid=$6 gid=$7 node=$8
smoke=$(cd "$(dirname "$0")" && pwd)
variable=${launcher^^}_EXECUTABLE_PATH
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

ip link set lo up
if [ "$network" = silent ]; then
  ip link add silent0 type dummy
  ip addr add 10.99.0.1/24 dev silent0
  ip link set silent0 up
  ip route add default via 10.99.0.254
  echo 'nameserver 10.99.0.53' > "$scratch/resolv.conf"
  mount --bind "$scratch/resolv.conf" "$(realpath /etc/resolv.conf)"
  # Firefox looks this machine's own name up for its profile lock, stock Firefox too.
  { cat /etc/hosts; echo "127.0.1.1 $(uname -n)"; } > "$scratch/hosts"
  mount --bind "$scratch/hosts" /etc/hosts
fi
browser=$(dirname "$(realpath "${!variable}")")
mount --bind "$browser" "$browser"
mount -o remount,bind,ro "$browser"

run() {
  echo "== $launcher, network: $network, $(basename "$1")"
  mkdir -p "$scratch/home"
  chown "$uid:$gid" "$scratch/home"
  chmod 755 "$scratch"
  # What the last line of a script says is when it was done: only exiting is left.
  local out
  out=$(cd "$scratch/home" && timeout 90 setpriv --reuid "$uid" --regid "$gid" --clear-groups \
    env -u XDG_CACHE_HOME -u XDG_CONFIG_HOME -u "${launcher^^}_TELEMETRY" -u DO_NOT_TRACK \
    HOME="$scratch/home" "$@" "$launcher" "$network")
  echo "$out"
  local waited=$(( $(date +%s) - $(tail -n1 <<< "$out") ))
  [ "$waited" -le 3 ] || { echo "::error::$launcher ($1): the process took $waited s to exit"; exit 1; }
  rm -rf "$scratch/home"
}

run "$venv/bin/python" -I "$smoke/offline.py"
run "$node" "$npm/offline.mjs"
