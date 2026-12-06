#!/bin/sh
# Build the install bundle for the TV box in a NEW directory.
#   sh scripts/box_bundle.sh OUTDIR [FILLED_RELAY_TOML]
# Contains the clipsync and meshcore packages, the unit, the installer and, if
# given, the filled hub config (a secret: keep OUTDIR outside the repo).
set -eu
umask 077
repo=$(dirname -- "$(dirname -- "$(readlink -f -- "$0")")")
out=${1:?usage: box_bundle.sh OUTDIR [FILLED_RELAY_TOML]}
[ ! -e "$out" ] || { echo "refusing: $out already exists" >&2; exit 1; }
mkdir -p -- "$out/clipsync" "$out/meshcore"
cp -- "$repo"/clipsync/*.py "$out/clipsync/"
cp -- "$repo"/meshcore/*.py "$out/meshcore/"
cp -- "$repo/deploy/clipsync-relay.service" "$repo/deploy/box/install.sh" \
    "$repo/deploy/box/wait_for_address.py" "$repo/deploy/box/nft_rule.py" "$out/"
if [ $# -ge 2 ]; then cp -- "$2" "$out/relay.toml"; fi
echo "bundle ready: $out"
