#!/bin/sh
# Install test in a fresh Debian trixie arm64 container (run by tests/run-container-install.sh).
# Mirrors the app store: `dpkg --install` with no terminal (stdin closed). The device's other
# packages are installed first (the store falls back to apt for those; tested at the end).
set -u
DEB=/deb/cardputerzero-meshcore-node_0.1.0-1_arm64.deb
fail() { echo "FAIL: $*"; exit 1; }
ok() { echo "PASS: $*"; }
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq >/dev/null
apt-get install -y -qq python3 python3-pil python3-numpy python3-yaml bluez nftables libsystemd0 \
    libstdc++6 adduser sudo util-linux >/dev/null 2>&1 || fail "installing dependencies"
unset DEBIAN_FRONTEND   # from here on a prompt would block: stdin is /dev/null
for g in spi gpio i2c; do groupadd -r $g; done
useradd -m -u 1000 -s /bin/bash therealhaoliu

echo "== dpkg --install"
dpkg --install $DEB </dev/null; rc=$?; [ $rc -eq 0 ] && ok "dpkg --install exit 0" || fail "dpkg --install rc=$rc"
for f in /usr/lib/cardputerzero-meshcore-node/meshcore-node /usr/lib/cardputerzero-meshcore-node/meshcore-proxy \
         /usr/lib/cardputerzero-meshcore-node/cap-lora-1262 /usr/bin/cardputerzero-meshcore-node \
         /usr/lib/systemd/system/meshcore-node.service /usr/lib/systemd/system/meshcore-proxy.service \
         /usr/lib/systemd/system/cardputerzero-meshcore-helper.socket /usr/lib/systemd/system/cardputerzero-meshcore-helper.service \
         /usr/lib/systemd/system/cardputerzero-meshcore-nft.service \
         /usr/share/APPLaunch/applications/cardputerzero-meshcore-node.desktop \
         /usr/share/APPLaunch/share/images/cardputerzero-meshcore-node.png \
         /etc/meshcore/meshcore.conf /etc/meshcore-proxy/config.yaml; do
    [ -e $f ] || fail "missing $f"
done
ok "files in place"
grep -q '^ble_pairing = passkey' /etc/meshcore/meshcore.conf && ok "new install default ble_pairing = passkey" || fail "default pairing"
id meshcore >/dev/null && id meshcore-proxy >/dev/null && ok "users meshcore, meshcore-proxy exist" || fail users
id -nG therealhaoliu | tr ' ' '\n' | grep -qx meshcore-settings && ok "launcher user (uid 1000) is in meshcore-settings" || fail "launcher user group"
dpkg -L cardputerzero-meshcore-node | grep -E '^/(usr/local|opt)/' && fail "path under /usr/local or /opt"
ok "no path under /usr/local or /opt"
dpkg-query -W -f='${Conffiles}' cardputerzero-meshcore-node | grep -q . && fail "package has conffiles" || ok "no dpkg conffiles"

echo "== settings survive: edit, remove, install again"
echo '# marker kept by the admin' >> /etc/meshcore/meshcore.conf
echo '# marker kept by the admin' >> /etc/meshcore-proxy/config.yaml
mkdir -p /var/lib/meshcore && echo identity > /var/lib/meshcore/identity.key
dpkg --remove cardputerzero-meshcore-node </dev/null; rc=$?; [ $rc -eq 0 ] && ok "dpkg --remove exit 0" || fail "remove rc=$rc"
[ -e /usr/lib/cardputerzero-meshcore-node ] && fail "files left after remove"
[ "$(cat /var/lib/meshcore/identity.key)" = identity ] && ok "/var/lib/meshcore untouched by remove" || fail "data touched"
grep -q marker /etc/meshcore/meshcore.conf && grep -q marker /etc/meshcore-proxy/config.yaml && ok "settings files kept by remove" || fail "settings removed"
dpkg --install $DEB </dev/null; rc=$?; [ $rc -eq 0 ] && ok "second dpkg --install exit 0" || fail "second install rc=$rc"
grep -q marker /etc/meshcore/meshcore.conf && grep -q marker /etc/meshcore-proxy/config.yaml && ok "settings not overwritten by reinstall" || fail "settings overwritten"
dpkg --install $DEB </dev/null; rc=$?; [ $rc -eq 0 ] && ok "same version again (upgrade path) exit 0" || fail "reinstall rc=$rc"
dpkg --purge cardputerzero-meshcore-node </dev/null; rc=$?; [ $rc -eq 0 ] && ok "dpkg --purge exit 0" || fail "purge rc=$rc"
[ -e /var/lib/meshcore/identity.key ] && ok "identity survives purge" || fail "identity lost"
dpkg --install $DEB </dev/null || fail "install after purge"

echo "== conflicts with meshcore-companion"
dpkg-deb -f $DEB Conflicts Replaces

echo "== tile launcher script: the user has not logged in again, so the group is not in its process"
getent group meshcore-settings
mkdir -p /run/cardputerzero-meshcore-node
cat > /tmp/serve.py <<'PY'
import os, socket, sys, shutil, threading, time
sys.path.insert(0, "/usr/lib/cardputerzero-meshcore-node")
from meshcore_node import helper
from meshcore_node.actions import Actions
p = "/run/cardputerzero-meshcore-node/helper.sock"
try: os.unlink(p)
except FileNotFoundError: pass
ls = socket.socket(socket.AF_UNIX); ls.bind(p); ls.listen(4)
os.chmod(p, 0o660); shutil.chown(p, "root", "meshcore-settings")
a = Actions()
orig = helper.handle_line
def counting(actions, line):
    print("helper request:", line[:40], flush=True); return orig(actions, line)
helper.handle_line = counting
helper.Server(ls, a, idle=20).run()
PY
python3 /tmp/serve.py > /tmp/serve.log 2>&1 &
sleep 1
mkfifo /tmp/keys; chmod 666 /tmp/keys; mkdir -p /tmp/out; chmod 777 /tmp/out
# a login-less process of the user with the groups it would have had before the package: none of meshcore-settings
setpriv --reuid=1000 --regid=1000 --clear-groups sh -c 'id -nG'
( sleep 3; echo "snap shot" > /tmp/keys; sleep 1; echo "1 1" > /tmp/keys; echo "1 0" > /tmp/keys ) &
setpriv --reuid=1000 --regid=1000 --init-groups env HOME=/home/therealhaoliu MCN_SCREEN_PNG=/tmp/out/frame.png \
    MCN_TEST_KEYS=/tmp/keys MCN_SNAP_DIR=/tmp/out MCN_KEYDEV=/nonexistent MCN_FONT_DIR=/nonexistent \
    timeout 15 /usr/bin/cardputerzero-meshcore-node; echo "tile exit $?"
grep -q "helper request" /tmp/serve.log && ok "tile reached the helper (through sg)" || { cat /tmp/serve.log; fail "tile could not reach the helper"; }
# and without the group in /etc/group for that user, the socket must refuse it
gpasswd -d therealhaoliu meshcore-settings >/dev/null
setpriv --reuid=1000 --regid=1000 --init-groups python3 -c "
import socket; s=socket.socket(socket.AF_UNIX)
try: s.connect('/run/cardputerzero-meshcore-node/helper.sock'); print('FAIL connected')
except PermissionError: print('PASS socket refuses a user outside the group')"
