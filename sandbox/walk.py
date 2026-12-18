#!/usr/bin/env python3
"""Test sandbox: run the real helper (with a pretend system underneath) and the real tile (PNG
screen, key FIFO), walk every page by key presses and save a PNG of each in docs/screens/.

    python3 sandbox/walk.py [--out docs/screens] [--fonts DIR]

Needs Pillow and PyYAML. Nothing here touches a real device, unit, firewall or Bluetooth.
"""

import argparse
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from meshcore_node import helper  # noqa: E402
from meshcore_node.actions import Actions  # noqa: E402
from meshcore_node.config import Paths  # noqa: E402

PROXY_YAML = """\
upstream: {type: tcp, address: "127.0.0.1:5000"}
metrics: {bind: "127.0.0.1:9091"}
listeners:
  - {name: observer, role: observer, bind: "127.0.0.1:5022", cursor_group: observer}
  - {name: meshterm, role: admin, bind: "127.0.0.1:5023", cursor_group: meshterm,
     allow_private_key_export: false, allow_factory_reset: false}
"""
ESC, ENTER, UP, DOWN, KEY_D = 1, 28, 103, 108, 32
DIGITS = {c: k for k, c in zip(range(2, 12), "1234567890")}
CHARS = {**DIGITS, ".": 52, "/": 53}


class SandboxSystem:
    """A pretend systemd, BlueZ, journal and nftables, with a little state."""

    def __init__(self) -> None:
        self.active = {"meshcore-node.service": True, "meshcore-proxy.service": True}
        self.enabled = {"meshcore-node.service": True, "meshcore-proxy.service": False}
        self.pairable = False
        self.code = None
        self.nft = ""
        self.calls = []

    def run(self, argv, stdin="", timeout=20.0):
        self.calls.append(list(argv))
        if argv[0] == "systemctl":
            verb, unit = argv[1], argv[2]
            if verb == "is-active":
                return (0, "active") if self.active[unit] else (3, "inactive")
            if verb == "is-enabled":
                return (0, "enabled") if self.enabled[unit] else (1, "disabled")
            if verb in ("start", "restart"):
                self.active[unit] = True
            elif verb == "stop":
                self.active[unit] = False
            elif verb in ("enable", "disable"):
                self.enabled[unit] = verb == "enable"
            return 0, ""
        if argv[0] == "busctl":
            if argv[1] == "set-property" and argv[5] == "Pairable":
                self.pairable = argv[7] == "true"
            if argv[1] == "get-property":
                return 0, "b true" if self.pairable else "b false"
            if argv[1] == "--json=short":
                return 0, json.dumps({"data": [{"/org/bluez/hci0/dev_AA": {"org.bluez.Device1": {
                    "Alias": {"type": "s", "data": "Hao's iPhone"},
                    "Connected": {"type": "b", "data": True}}}}]})
            return 0, ""
        if argv[0] == "journalctl":
            return 0, ("BLE: advertising\n" + (f"BLE: pairing code {self.code}\n" if self.code else ""))
        if argv[0] == "nft":
            self.nft = stdin
            return 0, ""
        return 127, "unexpected command"


def fake_node(port: int) -> None:
    """A node behind the observer port: answers app start (name) and get contacts (count)."""
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", port))
    ls.listen(4)

    def serve(conn):
        with conn:
            buf = b""
            while True:
                data = conn.recv(1024)
                if not data:
                    return
                buf += data
                while len(buf) >= 3:
                    n = struct.unpack("<H", buf[1:3])[0]
                    if len(buf) < 3 + n:
                        break
                    cmd, buf = buf[3], buf[3 + n:]
                    out = None
                    if cmd == 1:
                        out = bytes([5, 1, 22, 22]) + b"K" * 32 + bytes(22) + "TRHL-CardputerZero".encode()
                    elif cmd == 4:
                        out = bytes([2]) + struct.pack("<I", 37)
                    if out:
                        conn.sendall(b">" + struct.pack("<H", len(out)) + out)

    def loop():
        while True:
            conn, _ = ls.accept()
            threading.Thread(target=serve, args=(conn,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()


class Walk:
    def __init__(self, out: Path, fonts: str) -> None:
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="mcn"))
        paths = Paths(node_conf=self.tmp / "meshcore.conf", proxy_conf=self.tmp / "proxy.yaml",
                      state_dir=self.tmp / "state", run_dir=self.tmp / "run")
        paths.node_conf.write_text("spi_dev = /dev/spidev0.1\nble_pairing = justworks\n")
        paths.proxy_conf.write_text(PROXY_YAML)
        self.paths, self.system = paths, SandboxSystem()
        self.sock_path = str(self.tmp / "h.sock")
        ls = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ls.bind(self.sock_path)
        ls.listen(4)
        self.server = helper.Server(ls, Actions(paths, self.system), idle=3600)
        threading.Thread(target=self.server.run, daemon=True).start()
        fake_node(5022)
        self.fifo = str(self.tmp / "keys")
        os.mkfifo(self.fifo)
        env = dict(os.environ, MCN_SCREEN_PNG=str(self.tmp / "frame.png"), MCN_TEST_KEYS=self.fifo,
                   MCN_SNAP_DIR=str(out), MCN_SOCKET=self.sock_path, MCN_FONT_DIR=fonts,
                   MCN_KEYDEV="/nonexistent", PYTHONPATH=str(ROOT))
        self.proc = subprocess.Popen([sys.executable, "-m", "meshcore_node.tile"], env=env, cwd=ROOT)
        self.f = open(self.fifo, "w", buffering=1)
        time.sleep(1.5)

    def press(self, *codes: int) -> None:
        for c in codes:
            self.f.write(f"{c} 1\n")
            time.sleep(0.05)
            self.f.write(f"{c} 0\n")
            time.sleep(0.25)

    def type(self, text: str) -> None:
        self.press(*[CHARS[c] for c in text])

    def snap(self, name: str, wait: float = 0.3) -> None:
        time.sleep(wait)
        self.f.write(f"snap {name}\n")
        time.sleep(0.4)
        print("snap", name)

    def steps(self) -> None:
        s, p = self.snap, self.press
        s("01-top")
        p(ENTER); s("02-node")
        p(DOWN, DOWN, ENTER); s("03-node-restart-confirm"); p(ESC)
        p(DOWN, ENTER); time.sleep(1.2); s("04-node-status"); p(ESC, ESC)
        p(DOWN, ENTER); s("05-phone-app")
        p(DOWN, DOWN, ENTER); s("06-pairing-method"); p(UP, ENTER); s("07-pairing-method-set")
        p(UP, ENTER); s("08-pair-waiting")
        self.system.code = "042917"; time.sleep(1.6); s("09-pair-code"); p(ESC, ESC)
        p(DOWN, ENTER); s("10-shared-access")
        p(DOWN, ENTER); s("11-access-ports")
        p(ENTER); s("12-port"); p(DOWN, ENTER); s("13-port-permissions"); p(DOWN, ENTER)  # set Chat
        s("14-port-permissions-set")
        p(DOWN, ENTER); s("15-allowed-empty"); p(ENTER); self.type("192.168.71.0/24"); s("16-allowed-entry")
        p(ENTER); s("17-allowed-list"); p(KEY_D); s("18-allowed-remove-confirm"); p(ESC, ESC, ESC)
        p(DOWN, DOWN, ENTER); self.type("5000"); p(ENTER); s("19-port-refused")
        time.sleep(0.3); p(ENTER); self.type("5024"); s("20-add-port-entry"); p(ENTER); s("21-new-port")
        p(DOWN, DOWN, DOWN, DOWN, ENTER); s("22-port-remove-confirm"); p(ENTER); s("23-ports-after-remove")
        p(ESC, ESC, UP)
        p(DOWN, DOWN, ENTER); s("24-help"); p(ENTER); s("25-help-page"); p(ESC, ESC)
        p(UP, UP, UP, ENTER, ENTER); s("26-node-running-toggled")  # Node > Running off
        p(ESC)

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
               MCN_KEYDEV="/nonexistent", PYTHONPATH=str(ROOT))
    proc = subprocess.Popen([sys.executable, "-m", "meshcore_node.tile"], env=env, cwd=ROOT)
    with open(fifo, "w", buffering=1) as f:
        time.sleep(1.5)
        f.write("snap 27-no-helper\n")
        time.sleep(0.6)
        f.write("1 1\n1 0\n")
        proc.wait(5)
    print("snap 27-no-helper")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "screens")
    ap.add_argument("--fonts", default="/usr/share/APPLaunch/share/font/")
    a = ap.parse_args()
    w = Walk(a.out, a.fonts)
    w.steps()
    rc = w.finish()
    print("tile exit code", rc)
    no_helper(a.out, a.fonts)
    sys.exit(0 if rc == 0 else 1)
