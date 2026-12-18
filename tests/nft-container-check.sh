#!/bin/sh
# Feed the generated nftables ruleset to the real nft (1.1.3, as on the device) in a trixie arm64
# container: a good ruleset must load (twice, and be removed), a broken one must be refused.
# usage: tests/nft-container-check.sh   (needs podman and python3 with this repo importable)
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
python3 - "$HERE" "$T" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from meshcore_node import nft
ports = [{"name": "c", "port": 5025, "local_only": False, "allowed": ["192.168.71.0/24", "fd00::/8"]},
         {"name": "d", "port": 5026, "local_only": False, "allowed": ["10.9.8.7/32"]}]
good = nft.ruleset(ports)
open(sys.argv[2] + "/good.nft", "w").write(good)
open(sys.argv[2] + "/empty.nft", "w").write(nft.ruleset([]))
open(sys.argv[2] + "/bad.nft", "w").write(good.replace("policy accept", "policy acceptt"))
PY
podman run --rm --platform linux/arm64 --cap-add NET_ADMIN -v "$T":/t:ro docker.io/library/debian:trixie sh -c '
apt-get update -qq >/dev/null && apt-get install -y -qq nftables >/dev/null 2>&1
nft --version
nft -c -f /t/good.nft && echo "PASS good ruleset checks"
nft -c -f /t/bad.nft >/dev/null 2>&1 && echo "FAIL broken ruleset accepted" || echo "PASS broken ruleset refused"
nft -f /t/good.nft && nft -f /t/good.nft && nft list table inet cardputerzero_meshcore_node >/dev/null && echo "PASS loads twice (replaced, not stacked)"
nft list table inet cardputerzero_meshcore_node | grep -c "tcp dport" | sed "s/^/rules for the two ports: /"
nft -f /t/empty.nft && ! nft list table inet cardputerzero_meshcore_node >/dev/null 2>&1 && echo "PASS empty ruleset drops the table"
nft -f /t/empty.nft && echo "PASS dropping an absent table is fine"'
