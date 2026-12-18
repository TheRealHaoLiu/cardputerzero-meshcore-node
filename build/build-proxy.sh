#!/bin/sh
# Cross-build mhutchinson/meshcore-proxy for linux/arm64 on the Mac: static, unchanged source.
#   build/build-proxy.sh <meshcore-proxy checkout at v0.1.0 (90a39c1)> <output dir>
# -trimpath without -s -w: this is the build that reproduces the binary already on the device.
set -eu
SRC=${1:?meshcore-proxy checkout}; OUT=${2:?output dir}
test "$(git -C "$SRC" rev-parse HEAD)" = "90a39c11615f21c56a0c3b25d5294394d74352bf" \
    || { echo "not v0.1.0 (90a39c1)" >&2; exit 1; }
mkdir -p "$OUT"
cd "$SRC"
GOFLAGS=-mod=vendor CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -o "$OUT/meshcore-proxy" ./cmd/meshcore-proxy
file "$OUT/meshcore-proxy"
shasum -a 256 "$OUT/meshcore-proxy"
