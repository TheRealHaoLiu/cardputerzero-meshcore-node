#!/bin/sh
# usage: tests/run-container-upgrade-022.sh <deb dir> <image>
# <deb dir> holds the 0.2.1-1 and 0.2.2-1 debs; <image> as for tests/run-container-upgrade.sh.
# Runs the 0.2.1 -> 0.2.2 upgrade gate, then a fresh install of 0.2.2-1 in a new container.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
rc=0
for mode in upgrade fresh; do
    name=mcn-gate-022-$mode
    podman rm -f $name >/dev/null 2>&1
    podman run -d --name $name --platform linux/arm64 --systemd=always --cap-add NET_ADMIN \
        -v "$1":/deb:ro -v "$HERE":/repo:ro "$2" >/dev/null
    sleep 4
    podman exec $name sh /repo/tests/container-upgrade-022.sh $mode || rc=1
    podman rm -f $name >/dev/null
done
echo "== container exit code: $rc"
exit $rc
