#!/bin/sh
# Build the MeshCore node (env linux_companion_radio_ble_) for linux/arm64 in a Debian trixie arm64
# podman container, strip it, and print its commit and sha256.
#   build/build-node.sh <MeshCore checkout at the commit to build> <output dir>
# The checkout is only read (it is bind-mounted into the container; .pio goes in it): pass a clean
# scratch clone or worktree, not the working repository.
set -eu
SRC=${1:?MeshCore checkout}; OUT=${2:?output dir}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$OUT" "$OUT/pio-core"
podman build --platform linux/arm64 -t mcb-trixie-arm64-pio -f "$HERE/Containerfile.node" "$HERE"
podman run --rm --platform linux/arm64 -v "$SRC":/src -v "$OUT/pio-core":/pio-core -w /src \
    mcb-trixie-arm64-pio pio run -e linux_companion_radio_ble_
cp "$SRC/.pio/build/linux_companion_radio_ble_/program" "$OUT/meshcore-node.unstripped"
cp "$OUT/meshcore-node.unstripped" "$OUT/meshcore-node"
podman run --rm --platform linux/arm64 -v "$OUT":/o mcb-trixie-arm64-pio sh -c \
    'strip --strip-unneeded /o/meshcore-node && /o/meshcore-node --help | head -3'
echo "commit $(git -C "$SRC" rev-parse HEAD)"
shasum -a 256 "$OUT/meshcore-node"
