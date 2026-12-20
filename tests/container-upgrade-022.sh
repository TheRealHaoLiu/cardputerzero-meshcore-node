#!/bin/sh
# Gates for 0.2.2 in a Debian trixie arm64 container running systemd (tests/run-container-upgrade-022.sh):
# install 0.2.1-1, set cap_removed to keep, then `dpkg --install` 0.2.2-1: exit 0, no prompt,
# settings.json byte-identical after, listeners as before, the watcher unit running the new code.
# usage (inside): container-upgrade-022.sh [upgrade|fresh]; fresh = a fresh install of 0.2.2-1 alone.
set -u
OLD=/deb/cardputerzero-meshcore-node_0.2.1-1_arm64.deb
NEW=/deb/cardputerzero-meshcore-node_0.2.2-1_arm64.deb
PKG=cardputerzero-meshcore-node
S=/etc/$PKG/settings.json
FAILED=0
fail() { echo "FAIL: $*"; FAILED=1; }
ok() { echo "PASS: $*"; }
listeners() {
    ss -Htln | awk '{print $4}' | sort | tr '\n' ' '
}

if [ "${1:-upgrade}" = fresh ]; then
    echo "== fresh install of 0.2.2-1 alone"
    timeout 300 dpkg --install $NEW </dev/null >/tmp/fresh.log 2>&1; rc=$?
    [ $rc -eq 0 ] && ok "fresh dpkg --install 0.2.2-1 exit 0 (rc=$rc)" || { cat /tmp/fresh.log; fail "fresh rc=$rc"; }
    [ "$(dpkg-query -W -f='${Version}' $PKG)" = "0.2.2-1" ] && ok "0.2.2-1 installed" || fail "version"
    sleep 3
    echo "-- listeners: $(listeners)"
    ss -Htln | awk '{print $4}' | grep -q '^0.0.0.0:\|^\*:\|^\[::\]:' && fail "something listens on all addresses" || ok "nothing on 0.0.0.0"
    dpkg-query -W -f='${Conffiles}' $PKG | grep -q . && fail "conffiles" || ok "no dpkg conffiles"
    grep -q 'FAILED_LOOKS_TO_ACT = 3' /usr/lib/$PKG/meshcore_node/cap.py && ok "new watcher code" || fail "old watcher code"
    echo "== result: $([ $FAILED -eq 0 ] && echo ALL PASS || echo FAILURES)"
    exit $FAILED
fi

echo "== 0.2.1-1 installed as the device has it"
timeout 300 dpkg --install $OLD </dev/null >/tmp/old.log 2>&1; rc=$?
[ $rc -eq 0 ] && ok "0.2.1-1 installs (exit 0)" || { cat /tmp/old.log; fail "0.2.1-1 rc=$rc"; }
[ "$(dpkg-query -W -f='${Version}' $PKG)" = "0.2.1-1" ] && ok "0.2.1-1 installed" || fail "old version"
echo "-- settings.json before the edit:"; cat $S 2>/dev/null || echo "(none yet)"
PYTHONPATH=/usr/lib/$PKG python3 -s - <<'PY'
import json, os
from pathlib import Path
from meshcore_node import appsettings
from meshcore_node.config import Paths
p = Paths()
st = appsettings.load(p)
st["cap_removed"] = "keep"
appsettings.save(p, st)
print("saved:", json.dumps(json.loads(p.settings.read_text()), sort_keys=True))
PY
grep -q '"cap_removed": *"keep"' $S && ok "cap_removed is keep" || fail "cap_removed not keep"
sleep 3
sha256sum $S > /tmp/settings.before; cp -p $S /tmp/settings.copy
ls -l --time-style=+%s $S > /tmp/settings.ls.before
listeners > /tmp/listeners.before
python3 - <<'PY'
import yaml, json
d = yaml.safe_load(open('/etc/meshcore-proxy/config.yaml'))
print(json.dumps([l['bind'] for l in d['listeners']] + [d['upstream']['address'], d['metrics']['bind']]))
PY
echo "-- listeners before: $(cat /tmp/listeners.before)"
systemctl is-active meshcore-proxy.service cardputerzero-meshcore-nft.service cardputerzero-meshcore-helper.socket cardputerzero-meshcore-sampler.service

echo "== dpkg --install 0.2.2-1 (stdin closed: a prompt would fail it)"
timeout 300 dpkg --install $NEW </dev/null >/tmp/new.log 2>&1; rc=$?
grep -v '^(Reading\|^Preparing\|^Unpacking\|^Setting up' /tmp/new.log | sed 's/^/   | /'
[ $rc -eq 0 ] && ok "dpkg --install 0.2.2-1 exit 0, no prompt (rc=$rc)" || fail "dpkg --install 0.2.2-1 rc=$rc"
[ "$(dpkg-query -W -f='${Version}' $PKG)" = "0.2.2-1" ] && ok "0.2.2-1 installed" || fail "new version"
sha256sum -c /tmp/settings.before >/dev/null 2>&1 && ok "settings.json byte-identical (sha256)" || fail "settings.json changed"
cmp -s /tmp/settings.copy $S && ok "settings.json byte-identical (cmp against a copy)" || fail "settings.json differs from copy"
ls -l --time-style=+%s $S | cmp -s - /tmp/settings.ls.before && ok "settings.json not even rewritten (same mtime, size, mode)" || fail "settings.json mtime/size/mode changed"
grep -q '"cap_removed": *"keep"' $S && ok "cap_removed still keep" || fail "cap_removed changed"
sleep 3
listeners > /tmp/listeners.after
echo "-- listeners after:  $(cat /tmp/listeners.after)"
cmp -s /tmp/listeners.before /tmp/listeners.after && ok "listening sockets identical" || fail "listening sockets changed"
ss -Htln | awk '{print $4}' | grep -q '^0.0.0.0:\|^\*:\|^\[::\]:' && fail "something listens on all addresses" || ok "nothing on 0.0.0.0"
systemctl is-active meshcore-proxy.service cardputerzero-meshcore-nft.service cardputerzero-meshcore-helper.socket cardputerzero-meshcore-sampler.service
dpkg-query -W -f='${Conffiles}' $PKG | grep -q . && fail "conffiles" || ok "no dpkg conffiles"
grep -q 'FAILED_LOOKS_TO_ACT = 3' /usr/lib/$PKG/meshcore_node/cap.py && ok "the watcher code is the new one (3 failed looks)" || fail "old watcher code"
grep -q 'TRIES = 3' /usr/lib/$PKG/cap-lora-1262 && ok "cap-lora-1262 retries the ID read" || fail "old cap-lora-1262"
grep -rlE '/sys/class/rtc|1-0032|hwclock' /usr/lib/$PKG /usr/lib/systemd/system 2>/dev/null | grep -q . && fail "something names the clock chip" || ok "nothing names the clock chip"
grep -q 'ext5v.json' /usr/lib/$PKG/cap-lora-1262 && ok "cap-lora-1262 records ext5v.json" || fail "old cap-lora-1262"
grep -rl 'ext_5v_out' /usr/lib/$PKG/meshcore_node && fail "package code names the switch" || ok "nothing under meshcore_node/ names the switch"
ls /etc/$PKG
echo "== result: $([ $FAILED -eq 0 ] && echo ALL PASS || echo FAILURES)"
exit $FAILED
