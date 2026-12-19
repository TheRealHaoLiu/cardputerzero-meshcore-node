#!/bin/sh
# Gates for 0.2.0 in a Debian trixie arm64 container running systemd (tests/run-container-upgrade.sh).
#   a) 0.1.0-1 with settings shaped like Hao's device, then `dpkg --install` 0.2.0-1: exit 0, no
#      prompt, the access ports kept exactly, the migration applied once and not again;
#      the node with no Cap fails once and is not restarted; a node that crashes is restarted;
#      the tile's group reads the statistics store while the recorder writes it.
#   b) remove (data and settings kept), then a fresh install in a new container: default port
#      5000 on loopback only.
# usage (inside): container-upgrade.sh upgrade|fresh     /deb holds both debs, /repo this repository
set -u
OLD=/deb/cardputerzero-meshcore-node_0.1.0-1_arm64.deb
NEW=/deb/cardputerzero-meshcore-node_0.2.0-1_arm64.deb
PKG=cardputerzero-meshcore-node
fail() { echo "FAIL: $*"; FAILED=1; }
ok() { echo "PASS: $*"; }
FAILED=0
py() { PYTHONPATH=/usr/lib/$PKG python3 -s -c "$@"; }
listeners() {
    py "import yaml,json; d=yaml.safe_load(open('/etc/meshcore-proxy/config.yaml'))
print(json.dumps({'upstream': d['upstream']['address'], 'metrics': d.get('metrics'), 'listeners': d['listeners']}, sort_keys=True))"
}
sums() { sha256sum /etc/meshcore/meshcore.conf /etc/meshcore-proxy/config.yaml; ls /etc/meshcore /etc/meshcore-proxy /etc/$PKG; }
wait_state() {  # unit, wanted ActiveState, seconds
    i=0; while [ $i -lt "$3" ]; do
        [ "$(systemctl show -p ActiveState --value "$1")" = "$2" ] && return 0; sleep 1; i=$((i + 1)); done
    return 1
}

upgrade() {
    echo "== a) 0.1.0-1 as on the device"
    timeout 300 dpkg --install $OLD </dev/null >/tmp/old.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "0.1.0-1 installs (exit 0)" || { cat /tmp/old.log; fail "0.1.0-1 rc=$rc"; }
    python3 -c "import sys; sys.path[:0]=['/repo','/repo/tests']; import conftest
open('/etc/meshcore/meshcore.conf','w').write(conftest.NODE_CONF_010)
open('/etc/meshcore-proxy/config.yaml','w').write(conftest.PROXY_YAML_010)"
    systemctl restart meshcore-proxy.service cardputerzero-meshcore-nft.service
    sleep 2
    listeners > /tmp/before.json
    cp /etc/meshcore-proxy/config.yaml /tmp/proxy.before; cp /etc/meshcore/meshcore.conf /tmp/node.before
    echo "-- before:"; cat /tmp/before.json; echo

    echo "== a) dpkg --install 0.2.0-1 (stdin closed: a prompt would fail it)"
    timeout 300 dpkg --install $NEW </dev/null >/tmp/new.log 2>&1; rc=$?
    cat /tmp/new.log | grep -v '^(Reading\|^Preparing\|^Unpacking\|^Setting up' | sed 's/^/   | /'
    [ $rc -eq 0 ] && ok "dpkg --install 0.2.0-1 exit 0, no prompt" || fail "dpkg --install 0.2.0-1 rc=$rc"
    [ "$(dpkg-query -W -f='${Version}' $PKG)" = "0.2.0-1" ] && ok "0.2.0-1 installed" || fail "version"
    listeners > /tmp/after.json
    echo "-- after:"; cat /tmp/after.json; echo
    python3 - <<'PY' && ok "ports kept exactly (5022 observer, 5023 admin); none added but the app's 5991; upstream 5990" || fail "ports changed"
import json
b, a = json.load(open("/tmp/before.json")), json.load(open("/tmp/after.json"))
assert a["listeners"][:len(b["listeners"])] == b["listeners"], "existing listeners changed"
extra = a["listeners"][len(b["listeners"]):]
assert [l["name"] for l in extra] == ["cardputerzero-tool"], extra
t = extra[0]
assert t["bind"] == "127.0.0.1:5991" and t["role"] == "admin", t
assert t["allow_private_key_export"] is False and t["allow_factory_reset"] is False, t
assert a["upstream"] == "127.0.0.1:5990" and b["upstream"] == "127.0.0.1:5000"
assert a["metrics"] == b["metrics"]
PY
    grep -qx 'tcp_port = 5990' /etc/meshcore/meshcore.conf && ok "node settings: tcp_port = 5990" || fail "tcp_port"
    cmp -s /tmp/proxy.before /etc/meshcore-proxy/config.yaml.pre-0.2.0 && cmp -s /tmp/node.before /etc/meshcore/meshcore.conf.pre-0.2.0 \
        && ok "copies <name>.pre-0.2.0 equal the files before" || fail "backups"
    grep -q 'Ports follow the lab plan' /etc/meshcore-proxy/config.yaml && grep -q 'MeshTerm on the' /etc/meshcore-proxy/config.yaml \
        && ok "comments in the proxy settings kept" || fail "comments lost"
    stat -c '%a %U:%G' /etc/meshcore/meshcore.conf /etc/meshcore-proxy/config.yaml
    sums > /tmp/sums1
    echo "== a) the migration a second time, and the same package again"
    PYTHONPATH=/usr/lib/$PKG python3 -s -m meshcore_node.migrate; echo "migrate exit $?"
    PYTHONPATH=/usr/lib/$PKG python3 -s -m meshcore_node.migrate --check
    timeout 300 dpkg --install $NEW </dev/null >/tmp/new2.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "second dpkg --install 0.2.0-1 exit 0" || fail "second install rc=$rc"
    sums > /tmp/sums2
    cmp -s /tmp/sums1 /tmp/sums2 && ok "second run changed nothing (files and listing identical)" || { diff /tmp/sums1 /tmp/sums2; fail "second run changed files"; }

    echo "== a) firewall: every port guarded, loopback only"
    nft list table inet cardputerzero_meshcore_node > /tmp/nft.txt 2>&1 && cat /tmp/nft.txt
    for p in 5022 5023 5990 5991 9091; do
        grep -q "iifname \"lo\" tcp dport $p accept" /tmp/nft.txt && grep -q "tcp dport $p reject with tcp reset" /tmp/nft.txt \
            || fail "port $p not guarded"
    done
    grep -q 'iifname {\|iifname "eth\|iifname "wlan' /tmp/nft.txt && fail "a port is open beyond loopback" || ok "5022 5023 5990 5991 9091: lo accepted, rest refused"
    sleep 3
    systemctl is-active meshcore-proxy.service cardputerzero-meshcore-nft.service cardputerzero-meshcore-helper.socket cardputerzero-meshcore-sampler.service
    systemctl show -p Result,NRestarts meshcore-proxy.service | tr '\n' ' '; echo
    journalctl -u meshcore-proxy.service -o cat --no-pager | grep -i 'start request repeated\|failed' | tail -3 | sed 's/^/   | /'
    ss -Htln | awk '{print $4}' | sort | tr '\n' ' '; echo
    ss -Htln | awk '{print $4}' | grep -qx '127.0.0.1:5991' && ok "the proxy listens on 127.0.0.1:5991 (the app's port)" || fail "no 5991"
    ss -Htln | awk '{print $4}' | grep -q '^0.0.0.0:\|^\*:\|^\[::\]:' && fail "something listens on all addresses" || ok "nothing on 0.0.0.0"

    echo "== a) no Cap: the node fails once and is not restarted"
    systemctl reset-failed meshcore-node.service 2>/dev/null
    systemctl restart meshcore-node.service; sleep 1
    wait_state meshcore-node.service failed 20 || true
    s1=$(systemctl show -p NRestarts,Result,ExecMainStatus,ActiveState meshcore-node.service | tr '\n' ' ')
    echo "   right after start: $s1"
    echo "   (waiting 70 s: more than two RestartSec=30 periods)"; sleep 70
    s2=$(systemctl show -p NRestarts,Result,ExecMainStatus,ActiveState meshcore-node.service | tr '\n' ' ')
    echo "   70 s later:        $s2"
    starts=$(journalctl -u meshcore-node.service -o cat --no-pager | grep -c 'No Cap LoRa-1262 answered')
    journalctl -u meshcore-node.service -o cat --no-pager | tail -8 | sed 's/^/   | /'
    case "$s2" in *"NRestarts=0"*"ExecMainStatus=3"*"ActiveState=failed"*) ok "no Cap: exit 3, failed, NRestarts=0 after 70 s";; *) fail "no-Cap unit state: $s2";; esac
    [ "$(systemctl show -p ActiveState --value cardputerzero-meshcore-capwatch.service)" != active ] && ok "Cap watcher not left running" || fail "watcher running"

    echo "== a) a node that crashes (Cap on) is still restarted"
    mkdir -p /run/systemd/system/meshcore-node.service.d
    printf '[Service]\nExecStartPre=\nExecStartPre=/bin/true\nExecStart=\nExecStart=/bin/sh -c "exit 1"\nRestartSec=2\n' \
        > /run/systemd/system/meshcore-node.service.d/crash.conf
    systemctl daemon-reload; systemctl reset-failed meshcore-node.service; systemctl start meshcore-node.service; sleep 9
    n=$(systemctl show -p NRestarts --value meshcore-node.service)
    [ "$n" -ge 2 ] && ok "crash with exit 1: restarted ($n restarts in 9 s at RestartSec=2)" || fail "crash not restarted (NRestarts=$n)"
    systemctl stop meshcore-node.service; rm -r /run/systemd/system/meshcore-node.service.d; systemctl daemon-reload
    systemctl reset-failed meshcore-node.service

    echo "== a) the Cap watcher against a fake I2C device: one miss ignored, three act, Keep running records"
    (cd /repo && python3 -m pytest -q -p no:cacheprovider tests/test_cap.py 2>&1 | tail -1)

    echo "== a) statistics store: the recorder writes, the tile's group reads"
    stat -c '%a %U:%G %n' /var/lib/$PKG
    [ "$(stat -c '%a %U:%G' /var/lib/$PKG)" = "2750 meshcore-stats:meshcore-settings" ] && ok "data dir 2750 meshcore-stats:meshcore-settings" || fail "data dir"
    systemctl is-active --quiet cardputerzero-meshcore-sampler.service && ok "recorder running" || fail "recorder not running"
    sleep 3; systemctl stop cardputerzero-meshcore-sampler.service
    journalctl -u cardputerzero-meshcore-sampler.service -o cat --no-pager | tail -2 | sed 's/^/   | /'
    stat -c '%a %U:%G %n' /var/lib/$PKG/app.db
    [ "$(stat -c '%a %U:%G' /var/lib/$PKG/app.db)" = "640 meshcore-stats:meshcore-settings" ] && ok "app.db 640 meshcore-stats:meshcore-settings" || fail "app.db mode"
    rows=$(sqlite3 /var/lib/$PKG/app.db 'select count(*) from samples')
    [ "$rows" -ge 1 ] && ok "clean stop wrote the held row(s): $rows" || fail "no rows after clean stop"
    sqlite3 /var/lib/$PKG/app.db 'select data from samples' | grep -qi '"lat\|"lon\|latitude\|longitude' && fail "a position in the store" || ok "no position in the store"
    systemctl start cardputerzero-meshcore-sampler.service
    getent group meshcore-settings
    cat > /tmp/writer.py <<'PY'
import sys, time
sys.path.insert(0, "/usr/lib/cardputerzero-meshcore-node")
from pathlib import Path
from meshcore_node.store import Store
s = Store(Path("/var/lib/cardputerzero-meshcore-node/app.db"))
t0 = 2_000_000_000
for k in range(200):
    s.write([(t0 + k * 10 + i, {"rx": i, "nf": -110}) for i in range(10)])
print("writer: 2000 rows in 200 transactions")
PY
    cat > /tmp/reader.py <<'PY'
import sys, time
sys.path.insert(0, "/usr/lib/cardputerzero-meshcore-node")
from pathlib import Path
from meshcore_node import store
n = bad = 0; most = 0
end = time.time() + 6
while time.time() < end:
    rows = store.read_recent(Path("/var/lib/cardputerzero-meshcore-node/app.db"), 0)
    n += 1
    if rows is None: bad += 1
    else: most = max(most, len(rows))
print(f"reader: {n} reads, {bad} failed, up to {most} rows")
sys.exit(1 if bad or n < 5 else 0)
PY
    id therealhaoliu
    setpriv --reuid=1000 --regid=1000 --init-groups python3 -s /tmp/reader.py > /tmp/reader.out 2>&1 &
    rp=$!
    sleep 0.5
    setpriv --reuid="$(id -u meshcore-stats)" --regid="$(id -g meshcore-stats)" --clear-groups python3 -s /tmp/writer.py
    wait $rp; rrc=$?; cat /tmp/reader.out
    [ $rrc -eq 0 ] && ok "uid 1000 (group meshcore-settings, not root) read the store throughout the writes" || fail "reader failed"
    useradd -M -u 1001 other 2>/dev/null
    setpriv --reuid=1001 --regid=1001 --clear-groups python3 -s -c "
import sys; sys.path.insert(0, '/usr/lib/cardputerzero-meshcore-node')
from pathlib import Path; from meshcore_node import store
print('outsider read:', store.read_recent(Path('/var/lib/cardputerzero-meshcore-node/app.db'), 0))" \
        | grep -q 'outsider read: None' && ok "a user outside the group cannot read it" || fail "outsider could read"

    echo "== b) dpkg --remove: data and settings kept, firewall table gone"
    timeout 300 dpkg --remove $PKG </dev/null >/tmp/rm.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "dpkg --remove exit 0" || { cat /tmp/rm.log; fail "remove rc=$rc"; }
    [ -e /var/lib/$PKG/app.db ] && [ -e /etc/meshcore-proxy/config.yaml.pre-0.2.0 ] && ok "statistics and settings kept" || fail "data removed"
    nft list table inet cardputerzero_meshcore_node >/dev/null 2>&1 && fail "table left" || ok "nftables table removed"
    timeout 300 dpkg --install $NEW </dev/null >/tmp/re.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "install again after remove: exit 0" || fail "reinstall rc=$rc"
    listeners > /tmp/again.json
    cmp -s /tmp/after.json /tmp/again.json && ok "kept settings used as they were" || fail "settings changed on reinstall"
}

fresh() {
    echo "== b) fresh install of 0.2.0-1"
    timeout 300 dpkg --install $NEW </dev/null >/tmp/fresh.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "fresh dpkg --install exit 0" || { cat /tmp/fresh.log; fail "fresh rc=$rc"; }
    listeners
    py "import yaml; d=yaml.safe_load(open('/etc/meshcore-proxy/config.yaml'))
l=[x for x in d['listeners'] if x['name']!='cardputerzero-tool']
assert len(l)==1 and l[0]['bind']=='127.0.0.1:5000' and l[0]['role']=='admin', l
assert l[0]['allow_private_key_export'] is False and l[0]['allow_factory_reset'] is False
assert d['upstream']['address']=='127.0.0.1:5990'" && ok "one port 5000, this device only, full control (no key export, no reset)" || fail "default ports"
    grep -qx 'tcp_port = 5990' /etc/meshcore/meshcore.conf && ok "node on 5990" || fail "node port"
    [ ! -e /etc/meshcore/meshcore.conf.pre-0.2.0 ] && ok "fresh install: no migration copies" || fail "migration ran on fresh"
    sleep 2
    nft list table inet cardputerzero_meshcore_node
    ss -Htln | awk '{print $4}' | sort | tr '\n' ' '; echo
    ss -Htln | awk '{print $4}' | grep -qx '127.0.0.1:5000' && ok "5000 listening on 127.0.0.1" || fail "5000 not on loopback"
    ss -Htln | awk '{print $4}' | grep -q ':5000$' | grep -v 127.0.0.1 && fail "5000 beyond loopback"
    nft list table inet cardputerzero_meshcore_node | grep -q 'iifname "lo" tcp dport 5000 accept' && \
        nft list table inet cardputerzero_meshcore_node | grep -q 'tcp dport 5000 reject' && ok "5000: loopback accepted, rest refused" || fail "5000 not guarded"
    dpkg-query -W -f='${Conffiles}' $PKG | grep -q . && fail "conffiles" || ok "no dpkg conffiles"
    for u in meshcore meshcore-proxy meshcore-stats; do id $u >/dev/null || fail "user $u"; done
    ok "users meshcore, meshcore-proxy, meshcore-stats"
    id -nG therealhaoliu | tr ' ' '\n' | grep -qx meshcore-settings && ok "uid 1000 in meshcore-settings" || fail "launcher group"
}

case "${1:-}" in
    upgrade) upgrade ;;
    fresh) fresh ;;
    *) echo "usage: $0 upgrade|fresh"; exit 2 ;;
esac
echo "== result: $([ $FAILED -eq 0 ] && echo ALL PASS || echo FAILURES)"
exit $FAILED
