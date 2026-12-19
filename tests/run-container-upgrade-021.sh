#!/bin/sh
# usage: tests/run-container-upgrade-021.sh <deb dir> <image>
# <deb dir> holds the 0.2.0-1 and 0.2.1-1 debs; <image> as for tests/run-container-upgrade.sh.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
name=mcn-gate-021
podman rm -f $name >/dev/null 2>&1
podman run -d --name $name --platform linux/arm64 --systemd=always --cap-add NET_ADMIN \
    -v "$1":/deb:ro -v "$HERE":/repo:ro "$2" >/dev/null
sleep 4
podman exec $name sh /repo/tests/container-upgrade-021.sh
rc=$?
podman rm -f $name >/dev/null
echo "== container exit code: $rc"
exit $rc
