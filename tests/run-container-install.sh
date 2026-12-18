#!/bin/sh
# usage: tests/run-container-install.sh <deb dir>   (needs podman; arm64 Debian trixie container)
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
podman run --rm --platform linux/arm64 -v "$1":/deb:ro -v "$HERE":/repo:ro \
    docker.io/library/debian:trixie sh /repo/tests/container-install.sh
