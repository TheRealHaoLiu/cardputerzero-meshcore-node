#!/usr/bin/env python3
"""Test sandbox: run the real helper (with a pretend system and a pretend node underneath) and
the real tile (PNG screen, key FIFO), walk every page by key presses and save a PNG of each in
docs/screens/.

    python3 sandbox/walk.py [--out docs/screens] [--fonts DIR]

Needs Pillow and PyYAML. Nothing here touches a real device, unit, firewall or Bluetooth. Every
name, key, address and coordinate in it is made up. The pretend node listens on 127.0.0.1:5991
(the app's own proxy port) and the statistics store is filled with an hour of made-up minutes.
"""

import argparse
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from conftest import FakeNode, contact  # noqa: E402
from meshcore_node import collect, helper  # noqa: E402
from meshcore_node.actions import Actions  # noqa: E402
from meshcore_node.config import Paths  # noqa: E402
from meshcore_node.store import Store  # noqa: E402

NODE_CONF = """\
# MeshCore on the CardputerZero (sandbox)
spi_dev = /dev/spidev0.1
ble = true
ble_pairing = passkey
tcp_port = 5990
"""
PROXY_YAML = """\
upstream:
  type: tcp
  address: "127.0.0.1:5990"
metrics:
  bind: "127.0.0.1:9091"
listeners:
  - name: "observer"
    role: "observer"
    bind: "127.0.0.1:5022"
    cursor_group: "observer"
  - name: "meshterm"
    role: "admin"
    bind: "127.0.0.1:5023"
    cursor_group: "meshterm"
    allow_private_key_export: false
    allow_factory_reset: false
  - name: "cardputerzero-tool"
    role: "admin"
    bind: "127.0.0.1:5991"
    cursor_group: "cardputerzero-tool"
    replay_rx_log_on_sync: false
    allow_private_key_export: false
    allow_factory_reset: false
"""
ESC, ENTER, UP, DOWN, LEFT, RIGHT, KEY_D, KEY_H, BKSP = 1, 28, 103, 108, 105, 106, 32, 35, 14
SHIFT = 42
DIGITS = {c: k for k, c in zip(range(2, 12), "1234567890")}
LETTERS = dict(zip("qwertyuiopasdfghjklzxcvbnm", (16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 30, 31, 32,
                                                  33, 34, 35, 36, 37, 38, 44, 45, 46, 47, 48, 49, 50)))
CHARS = {**DIGITS, **LETTERS, ".": 52, "/": 53, "-": 12, " ": 57}
NODE_NAME = "\U0001F332 Sandbox Cardputer Zero"  # a tree emoji: the keyboard cannot type it
CONTACTS = [("Hilltop-Rpt", 2), ("Valley-Rpt", 2), ("Ridge-Rpt", 2), ("Library-Rpt", 2),
            ("Campus-Rpt", 2), ("Water-Tower", 2), ("Town-Room", 3), ("Hikers", 3),
            ("Alpha-TDeck", 1), ("Bravo-Phone", 1), ("Charlie-HT", 1), ("Delta-T1000", 1),
            ("Echo-Pager", 1), ("Weather-Stn", 4)]


def key_of(i: int) -> bytes:
    return bytes([0x10 + i]) * 32


class SandboxSystem:
    """A pretend systemd, BlueZ, journal, NetworkManager, ss and nftables, with a little state."""

    UNITS = ("meshcore-node.service", "meshcore-proxy.service", "bluetooth.service",
             "cardputerzero-meshcore-helper.socket", "cardputerzero-meshcore-sampler.service",
             "cardputerzero-meshcore-capwatch.service", "cardputerzero-meshcore-nft.service")

    def __init__(self) -> None:
        self.active = {u: True for u in self.UNITS}
        self.enabled = {u: True for u in self.UNITS}
        self.restarts = 0
        self.pairable = False
        self.code = None
        self.nft = ""
        self.calls = []

    def run(self, argv, stdin="", timeout=20.0):
        self.calls.append(list(argv))
        if argv[0] == "systemctl":
            verb = argv[1]
            if verb == "is-active":
                states = ["active" if self.active.get(u) else "inactive" for u in argv[2:]]
                return (0 if all(s == "active" for s in states) else 3), "\n".join(states)
            if verb == "is-enabled":
                return (0, "enabled") if self.enabled.get(argv[2]) else (1, "disabled")
            if verb == "show":
                on = self.active["meshcore-node.service"]
                return 0, (f"MainPID={4242 if on else 0}\nNRestarts={self.restarts}\nResult=success\n"
                           f"ExecMainStatus=0\nActiveState={'active' if on else 'inactive'}\n"
                           f"UnitFileState={'enabled' if self.enabled['meshcore-node.service'] else 'disabled'}")
            rest = [a for a in argv[2:] if not a.startswith("--")]
            for unit in rest:
                if verb in ("start", "restart") or (verb == "enable" and "--now" in argv):
                    self.active[unit] = True
                if verb in ("stop",) or (verb == "disable" and "--now" in argv):
                    self.active[unit] = False
                if verb in ("enable", "disable"):
                    self.enabled[unit] = verb == "enable"
                if verb == "restart":
                    self.restarts += 1
            return 0, ""
        if argv[0] == "busctl":
            if argv[1] == "set-property" and argv[5] == "Pairable":
                self.pairable = argv[7] == "true"
            if argv[1] == "get-property":
                return 0, "b true" if self.pairable else "b false"
            if argv[1] == "--json=short":
                return 0, json.dumps({"data": [{"/org/bluez/hci0/dev_AA": {"org.bluez.Device1": {
                    "Alias": {"type": "s", "data": "Sandbox iPhone"},
                    "Connected": {"type": "b", "data": True}}}}]})
            return 0, ""
        if argv[0] == "journalctl":
            return 0, ("BLE: advertising\n" + (f"BLE: pairing code {self.code}\n" if self.code else ""))
        if argv[0] == "nmcli":
            return 0, ("wlan1:connected:usb-wifi-Sandbox Home\nwlan0:unmanaged:\neth0:unavailable:\n"
                       "lo:connected (externally):lo\n")
        if argv[0] == "ss":
            return 0, ("0 0 127.0.0.1:5023 127.0.0.1:51544\n"
                       "0 0 127.0.0.1:5022 127.0.0.1:40112\n"
                       "0 0 127.0.0.1:5990 127.0.0.1:38810\n")
        if argv[0] == "nft":
            self.nft = stdin
            return 0, ""
        return 127, "unexpected command"


METRICS = {
    "upstream_connected": True, "reconnects": 2, "paths": 214,
    "sessions": {"observer": 1, "meshterm": 1, "cardputerzero-tool": 1},
    "unread": {"observer": 0, "meshterm": 3},
    "rf_payload": {"advert": 2876, "group_text": 1544, "path": 802, "trace": 377, "text": 290,
                   "ack": 248, "request": 112, "response": 96, "control": 31},
    "rf_route": {"flood": 5200, "direct": 1176},
    "channels": {"known": 1312, "unknown": 232},
}


def fill_store(path: Path, now: int) -> None:
    rnd = random.Random(7)
    s = Store(path)
    rows = []
    rx = tx = txa = rxa = 0
    rxf = rxd = txf = txd = 0
    for m in range(61):
        t = now - (60 - m) * 60
        a, b = rnd.randint(4, 14), rnd.randint(0, 4)
        rx += a + b
        rxf += a
        rxd += b
        c, d = rnd.randint(0, 3), rnd.randint(0, 2)
        tx += c + d
        txf += c
        txd += d
        txa += rnd.randint(0, 2)
        rxa += rnd.randint(4, 12)
        rows.append((t, {"nf": -112 + rnd.randint(-3, 3), "rssi": -90 + rnd.randint(-15, 15),
                         "snr": round(rnd.uniform(-6, 11), 2), "rx": rx, "tx": tx, "rxf": rxf,
                         "rxd": rxd, "txf": txf, "txd": txd, "txa": txa, "rxa": rxa, "rxe": m // 9}))
    s.write(rows)
    s.close()


class Walk:
    def __init__(self, out: Path, fonts: str) -> None:
        self.out = out
        if out.exists():
            for old in out.glob("*.png"):
                old.unlink()
        out.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="mcn"))
        t = self.tmp
        net = t / "net"
        for n, state in (("lo", "unknown"), ("eth0", "down"), ("wlan0", "down"), ("wlan1", "up")):
            (net / n).mkdir(parents=True)
            (net / n / "operstate").write_text(state + "\n")
        bat = t / "bat"
        bat.mkdir()
        (bat / "capacity").write_text("78\n")
        (bat / "voltage_now").write_text("3952000\n")
        (bat / "status").write_text("Discharging\n")
        paths = Paths(node_conf=t / "meshcore.conf", proxy_conf=t / "proxy.yaml", state_dir=t / "state",
                      run_dir=t / "run", data_dir=t / "data", proxy_paths=t / "paths.json", sys_net=net,
                      battery=bat)
        paths.node_conf.write_text(NODE_CONF)
        paths.proxy_conf.write_text(PROXY_YAML)
        paths.run_dir.mkdir()
        paths.cap_state.write_text(json.dumps({"cap": "attached", "at": time.time()}))
        paths.ext5v_state.write_text(json.dumps({"on": True, "at": time.time()}))
        paths.data_dir.mkdir()
        now = int(time.time())
        fill_store(paths.store, now)
        heard = [(0, 46, -61, 0, 40), (1, 22, -84, 0, 130), (6, -14, -109, 2, 300), (9, 31, -78, 1, 610),
                 (3, 8, -101, 0xFF, 1500)]
        paths.proxy_paths.write_text(json.dumps({"records": [
            {"pub_key_hex": key_of(i).hex(), "recv_timestamp": now - ago, "path_len": pl, "path_hex": "",
             "last_snr": snr, "last_rssi": rssi} for i, snr, rssi, pl, ago in heard]}))
        self.paths, self.system = paths, SandboxSystem()

        # The pretend node on the app's own port.
        self.node = FakeNode()
        self.node.ls.close()
        ls = socket.socket()
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", 5991))
        ls.listen(8)
        self.node.ls = ls
        threading.Thread(target=self.node._loop, daemon=True).start()
        self.node.state.update(name=NODE_NAME, lat=12345678, lon=-23456789)  # made up
        self.node.contacts = [contact(key_of(i), typ, name) for i, (name, typ) in enumerate(CONTACTS)]

        # What /proc and the proxy's metrics would say.
        ticks = {"n": 50000}

        def process(pid, proc="/proc"):
            if pid <= 0:
                return {}
            ticks["n"] += 9
            return {"cpu_ticks": ticks["n"], "rss_kb": 11264, "hz": 100}
        collect.process = process
        collect.proxy = lambda paths, timeout=2.0: json.loads(json.dumps(METRICS))

        self.sock_path = str(t / "h.sock")
        hs = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        hs.bind(self.sock_path)
        hs.listen(4)
        self.server = helper.Server(hs, Actions(paths, self.system), idle=3600)
        threading.Thread(target=self.server.run, daemon=True).start()
        self.fifo = str(t / "keys")
        os.mkfifo(self.fifo)
        env = dict(os.environ, MCN_SCREEN_PNG=str(t / "frame.png"), MCN_TEST_KEYS=self.fifo,
                   MCN_SNAP_DIR=str(out), MCN_SOCKET=self.sock_path, MCN_FONT_DIR=fonts,
                   MCN_KEYDEV="/nonexistent", MCN_STORE=str(paths.store), PYTHONPATH=str(ROOT))
        self.proc = subprocess.Popen([sys.executable, "-m", "meshcore_node.tile"], env=env, cwd=ROOT)
        self.f = open(self.fifo, "w", buffering=1)
        time.sleep(2.0)

    def press(self, *codes: int) -> None:
        for c in codes:
            self.f.write(f"{c} 1\n")
            time.sleep(0.05)
            self.f.write(f"{c} 0\n")
            time.sleep(0.3)

    def type(self, text: str) -> None:
        for ch in text:
            if ch.isupper():
                self.f.write(f"{SHIFT} 1\n")
                self.press(CHARS[ch.lower()])
                self.f.write(f"{SHIFT} 0\n")
            else:
                self.press(CHARS[ch])

    def snap(self, name: str, wait: float = 0.4) -> None:
        time.sleep(wait)
        self.f.write(f"snap {name}\n")
        time.sleep(0.5)
        print("snap", name)

    def steps(self) -> None:
        s, p = self.snap, self.press
        # Status and the seven stats pages
        s("01-status", 1.0)
        for name in ("02-signal", "03-traffic", "04-packet-types", "05-airtime"):
            p(RIGHT); s(name)
        p(RIGHT); s("06-mesh", 2.5)
        p(RIGHT); s("07-clients")
        p(RIGHT); s("08-system", 1.0)
        p(LEFT, LEFT, LEFT, LEFT, LEFT, LEFT, LEFT)
        # Settings
        p(ENTER); s("09-settings")
        p(ENTER); s("10-node")  # the name slides
        time.sleep(1.5); s("11-node-name-sliding", 0)
        p(ENTER); s("12-name-editor")
        p(BKSP, BKSP, BKSP, BKSP); self.type("Unit"); s("13-name-edited")
        p(ENTER); s("14-name-confirm"); p(ENTER); time.sleep(0.6); s("15-name-done")
        p(DOWN, ENTER); s("16-radio")
        p(DOWN, ENTER); s("17-radio-bandwidth"); p(UP, ENTER)
        p(DOWN, DOWN, DOWN, ENTER); s("18-radio-confirm"); p(ESC, ESC)
        p(DOWN, ENTER); s("19-tx-power"); p(DOWN, DOWN, ENTER); s("20-tx-power-confirm"); p(ENTER)
        p(DOWN); s("21-position-row")
        p(ENTER); s("22-position-page"); p(ESC)
        p(DOWN, ENTER); s("23-send-advert"); p(DOWN, ENTER); s("24-advert-confirm"); p(ENTER)
        p(ESC)
        # Bluetooth
        p(DOWN, ENTER); s("25-bluetooth")
        p(DOWN, DOWN, ENTER); s("26-pair-waiting")
        self.system.code = "042917"; time.sleep(1.8); s("27-pair-code"); p(ESC); p(ESC)
        # Network
        p(DOWN, ENTER); s("28-network")
        p(ENTER); s("29-port"); p(DOWN, ENTER); s("30-permissions"); p(DOWN, ENTER)
        p(DOWN, ENTER); s("31-reach"); p(DOWN, DOWN, DOWN, ENTER); s("32-reach-confirm"); p(ENTER)
        s("33-reach-open"); p(ESC)
        p(DOWN, ENTER); s("34-allowed-empty"); p(ENTER); self.type("192.168.221.0/24"); s("35-allowed-entry")
        p(ENTER); s("36-allowed-list"); p(KEY_D); s("37-allowed-remove-confirm"); p(ESC, ESC, ESC)
        p(DOWN, DOWN, ENTER); self.type("5991"); p(ENTER); s("38-port-refused", 0.3)
        time.sleep(0.4); p(ENTER); self.type("5024"); s("39-add-port-entry"); p(ENTER); s("40-new-port")
        p(DOWN, DOWN, DOWN, DOWN, ENTER); s("41-port-remove-confirm"); p(ENTER); s("42-network-after-remove")
        p(DOWN, DOWN, DOWN, ENTER); s("43-metrics-port"); p(ESC, ESC)
        # Statistics: recording off empties the graphs
        p(DOWN, ENTER); s("44-statistics"); p(DOWN, ENTER); s("45-keep-for"); p(ESC)
        p(UP, ENTER); s("46-recording-off"); p(ESC, ESC)
        p(RIGHT); s("47-signal-recording-off", 1.0); p(LEFT)
        p(ENTER, DOWN, DOWN, DOWN, ENTER, ENTER, ESC)  # recording back on; Settings, on Statistics
        # Service and Help
        p(DOWN, ENTER); s("48-service"); p(DOWN, DOWN, ENTER); s("49-cap-policy"); p(ESC)
        p(KEY_H); s("50-service-help"); p(ESC, ESC)
        p(DOWN, ENTER); s("51-help"); p(ENTER); s("52-help-page"); p(DOWN, DOWN, DOWN); s("53-help-scrolled")
        p(ESC, ESC, ESC)
        # Turn the node off from Service; Status shows it stopped
        p(ENTER, DOWN, DOWN, DOWN, DOWN, ENTER, ENTER); time.sleep(0.5); s("54-node-stopped")
        p(ESC, ESC); s("55-status-stopped", 3.5)

    def finish(self) -> int:
        self.press(ESC)
        try:
            return self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return -1


def no_helper(out: Path, fonts: str) -> None:
    """The tile with no helper behind it (not installed, or no permission on the socket)."""
    tmp = Path(tempfile.mkdtemp(prefix="mcn"))
    fifo = str(tmp / "keys")
    os.mkfifo(fifo)
    env = dict(os.environ, MCN_SCREEN_PNG=str(tmp / "frame.png"), MCN_TEST_KEYS=fifo,
               MCN_SNAP_DIR=str(out), MCN_SOCKET=str(tmp / "none.sock"), MCN_FONT_DIR=fonts,
               MCN_KEYDEV="/nonexistent", MCN_STORE=str(tmp / "none.db"), PYTHONPATH=str(ROOT))
    proc = subprocess.Popen([sys.executable, "-m", "meshcore_node.tile"], env=env, cwd=ROOT)
    with open(fifo, "w", buffering=1) as f:
        time.sleep(1.5)
        f.write("snap 56-no-helper\n")
        time.sleep(0.6)
        f.write("1 1\n1 0\n")
        proc.wait(5)
    print("snap 56-no-helper")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "screens")
    ap.add_argument("--fonts", default="/usr/share/APPLaunch/share/font/")
    a = ap.parse_args()
    w = Walk(a.out, a.fonts)
    w.steps()
    rc = w.finish()
    print("tile exit code", rc)
    print("nft fed:", "yes" if w.system.nft else "no")
    no_helper(a.out, a.fonts)
    sys.exit(0 if rc == 0 else 1)
