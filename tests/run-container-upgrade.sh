#!/bin/sh
# usage: tests/run-container-upgrade.sh <deb dir> <image>
# <deb dir> holds the 0.1.0-1 and 0.2.0-1 debs. <image>: Debian trixie arm64 with systemd, python3,
# python3-pil, python3-numpy, python3-yaml, python3-pytest, bluez, nftables, iproute2, sqlite3,
# the groups spi, gpio, i2c and a user with uid 1000 (see tests/Containerfile.systemd).
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
rc=0
for mode in upgrade fresh; do
    name=mcn-gate-$mode
    podman rm -f $name >/dev/null 2>&1
    podman run -d --name $name --platform linux/arm64 --systemd=always --cap-add NET_ADMIN \
        -v "$1":/deb:ro -v "$HERE":/repo:ro "$2" >/dev/null
    sleep 4
    podman exec $name sh /repo/tests/container-upgrade.sh $mode || rc=1
    podman rm -f $name >/dev/null
done
echo "== unit tests on trixie's python3"
podman run --rm --platform linux/arm64 -v "$HERE":/repo:ro "$2" \
    sh -c 'cd /repo && python3 --version && python3 -m pytest -q -p no:cacheprovider tests 2>&1 | tail -3' || rc=1
exit $rc
