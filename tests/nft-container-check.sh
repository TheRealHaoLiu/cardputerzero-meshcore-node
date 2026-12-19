#!/bin/sh
# Feed the generated nftables ruleset to the real nft (1.1.3, as on the device) in a trixie arm64
# container: a good ruleset must pass `nft -c -f` and load (twice, replaced, and be removed); a
# deliberately broken one must be refused by the same check.
# usage: tests/nft-container-check.sh   (needs podman and python3 with PyYAML; this repo importable)
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
python3 - "$HERE" "$T" <<'PY'
import sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[1] + "/tests")
from conftest import PROXY_YAML, NODE_CONF, FakeRunner, make_paths
from meshcore_node import nft, proxycfg
from meshcore_node.actions import Actions
tmp = Path(tempfile.mkdtemp())
paths = make_paths(tmp)
paths.node_conf.write_text(NODE_CONF)
paths.proxy_conf.write_text(PROXY_YAML)
a = Actions(paths, FakeRunner())
# Hao's own case: a port open on wlan0 for meshcore01, the metrics port too, one with a list.
a.call("port_add", {"port": 5000, "role": "admin"})
a.call("port_reach", {"name": "access-1", "interfaces": ["wlan0"]})
a.call("port_reach", {"name": "observer", "interfaces": ["wlan0", "eth0"]})
a.call("allowed_set", {"name": "observer", "addresses": ["192.168.221.0/24", "fd00::/8"]})
a.call("metrics_reach", {"interfaces": ["wlan0"]})
a.call("metrics_allowed", {"addresses": ["192.168.221.10"]})
good = nft.ruleset(proxycfg.guarded_ports(paths))
out = Path(sys.argv[2])
(out / "good.nft").write_text(good)
(out / "empty.nft").write_text(nft.ruleset([]))
(out / "bad.nft").write_text(good.replace("reject with tcp reset", "reject with tcp resett", 1))
print(good)
PY
podman run --rm --platform linux/arm64 --cap-add NET_ADMIN -v "$T":/t:ro docker.io/library/debian:trixie sh -c '
apt-get update -qq >/dev/null && apt-get install -y -qq nftables >/dev/null 2>&1
nft --version
nft -c -f /t/good.nft && echo "PASS good ruleset passes nft -c -f"
nft -c -f /t/bad.nft >/dev/null 2>&1 && echo "FAIL broken ruleset accepted" || echo "PASS broken ruleset refused by nft -c -f"
nft -f /t/good.nft && nft -f /t/good.nft && nft list table inet cardputerzero_meshcore_node >/dev/null && echo "PASS loads twice (replaced, not stacked)"
nft list table inet cardputerzero_meshcore_node | grep -c "reject with tcp reset" | sed "s/^/reject rules (one per port): /"
nft -f /t/empty.nft && ! nft list table inet cardputerzero_meshcore_node >/dev/null 2>&1 && echo "PASS empty ruleset drops the table"
nft -f /t/empty.nft && echo "PASS dropping an absent table is fine"'
