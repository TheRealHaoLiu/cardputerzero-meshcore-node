import json
import socket
import struct
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meshcore_node.actions import Actions  # noqa: E402
from meshcore_node.config import Paths  # noqa: E402

# Hao's device as 0.1.0 left it (read 2026-12-18; no secrets, no position in it).
PROXY_YAML_010 = """\
# meshcore-proxy on the Cardputer Zero itself, 2026-12-13 (Hao: "and yes meshcore-proxy").
# Pinned: mhutchinson/meshcore-proxy v0.1.0, commit 90a39c1, built for linux/arm64.
# It holds the one TCP slot of the native node (meshcore-node.service, 127.0.0.1:5000)
# and gives each local client its own port. Bluetooth goes to the node directly.
# LOOPBACK ONLY: the companion protocol has no password and the proxy has no login.
# Do not bind a listener to the network without Hao's decision on how to guard it.
# Ports follow the lab plan for this radio (5020-5024): +2 observer, +3 admin.
upstream:
  type: tcp
  address: "127.0.0.1:5000"
  reconnect_delay: 2s
  command_timeout: 15s

storage:
  dir: "/var/lib/meshcore-proxy"
  ring_buffer_capacity: 5000

logging:
  level: "info"
  format: "text"

metrics:
  bind: "127.0.0.1:9091"

listeners:
  - name: "observer"
    role: "observer"
    bind: "127.0.0.1:5022"          # read-only: checks over SSH
    cursor_group: "observer"

  - name: "meshterm"
    role: "admin"
    bind: "127.0.0.1:5023"          # MeshTerm on the Zero's own screen
    cursor_group: "meshterm"
    replay_rx_log_on_sync: true
    allow_private_key_export: false
    allow_factory_reset: false
"""
# The same keys as the device's node settings (values: the package's defaults; the device's file
# has these keys and no ble, ble_pairing or tcp_port line).
NODE_CONF_010 = """\
# MeshCore on the CardputerZero
spi_dev = /dev/spidev0.1
gpio_chip = /dev/gpiochip0
lora_dio_1 = 23
lora_busy = 22
lora_reset = 26
lora_nss = -1
sx126x_dio2_as_rf_switch = true
sx126x_dio3_tcxo_voltage = 1.8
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
NODE_CONF = """\
# MeshCore on the CardputerZero
spi_dev = /dev/spidev0.1
ble_pairing = justworks
lora_nss = -1
tcp_port = 5990
"""


class FakeRunner:
    """Records every argv; answers from ``replies`` (first prefix match) else success."""

    def __init__(self) -> None:
        self.calls = []
        self.stdin = []
        self.replies = {}

    def run(self, argv, stdin="", timeout=20.0):
        self.calls.append(list(argv))
        self.stdin.append(stdin)
        for prefix, reply in self.replies.items():
            if list(argv[:len(prefix)]) == list(prefix):
                return reply
        return 0, ""


def make_paths(tmp_path: Path) -> Paths:
    net = tmp_path / "net"
    for n, state in (("lo", "unknown"), ("eth0", "down"), ("wlan0", "down"), ("wlan1", "up")):
        (net / n).mkdir(parents=True)
        (net / n / "operstate").write_text(state + "\n")
    return Paths(node_conf=tmp_path / "meshcore.conf", proxy_conf=tmp_path / "proxy.yaml",
                 state_dir=tmp_path / "state", run_dir=tmp_path / "run", data_dir=tmp_path / "data",
                 proxy_paths=tmp_path / "paths.json", sys_net=net, battery=tmp_path / "bat",
                 ext_5v=tmp_path / "ext_5v")


@pytest.fixture
def env(tmp_path):
    paths = make_paths(tmp_path)
    paths.node_conf.write_text(NODE_CONF)
    paths.proxy_conf.write_text(PROXY_YAML)
    runner = FakeRunner()
    clock = {"t": 1000.0}
    actions = Actions(paths, runner, now=lambda: clock["t"])
    return actions, paths, runner, clock


# -- a pretend node behind a TCP port (the app's proxy listener) --------------------------------

def self_info(name="TRHL node", lat=0, lon=0, tx=20, freq=869618, bw=62500, sf=8, cr=5,
              key=b"\x29\x74" + b"K" * 30) -> bytes:
    return (bytes([5, 1]) + struct.pack("<bb", tx, 22) + key + struct.pack("<ii", lat, lon)
            + bytes([0, 0, 0, 0]) + struct.pack("<II", freq, bw) + bytes([sf, cr]) + name.encode())


def device_info(repeat=0) -> bytes:
    return (bytes([13, 14, 175, 40]) + b"\x00" * 4 + b"3 Dec 2026".ljust(12, b"\0")
            + b"Linux".ljust(40, b"\0") + b"v1.19.0".ljust(20, b"\0") + bytes([repeat, 0]))


def contact(key: bytes, typ: int, name: str, lat=0, lon=0) -> bytes:
    return (bytes([3]) + key + bytes([typ, 0, 0]) + b"\0" * 64 + name.encode().ljust(32, b"\0")
            + struct.pack("<Iiii", 1797600000, lat, lon, 1797600000))


class FakeNode:
    """Answers the companion commands the app uses; records every command; can refuse one."""

    def __init__(self) -> None:
        self.seen = []
        self.state = {"name": "TRHL node", "lat": 0, "lon": 0, "tx": 20, "freq": 869618,
                      "bw": 62500, "sf": 8, "cr": 5, "repeat": 0}
        self.refuse = set()
        self.contacts = []
        self.push_first = True
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(4)
        self.port = ls.getsockname()[1]
        self.ls = ls
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                conn, _ = self.ls.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _reply(self, p: bytes):
        s, cmd = self.state, p[0]
        self.seen.append(p)
        if cmd in self.refuse:
            return [bytes([1, 6])]
        if cmd == 1:
            return [self_info(s["name"], s["lat"], s["lon"], s["tx"], s["freq"], s["bw"], s["sf"], s["cr"])]
        if cmd == 22:
            return [device_info(s["repeat"])]
        if cmd == 56:
            k = p[1]
            if k == 0:
                return [bytes([24, 0]) + struct.pack("<HIHB", 0, 3600 * 76, 0, 0)]
            if k == 1:
                return [bytes([24, 1]) + struct.pack("<hbbII", -111, -87, 37, 2160, 16740)]
            return [bytes([24, 2]) + struct.pack("<7I", 6551, 412, 300, 112, 5000, 1551, 7)]
        if cmd == 20:
            return [bytes([12]) + struct.pack("<HII", 0, 212, 1024)]
        if cmd == 4:
            return ([bytes([2]) + struct.pack("<I", len(self.contacts))] + self.contacts + [bytes([4])])
        if cmd == 8:
            s["name"] = p[1:].decode()
            return [bytes([0])]
        if cmd == 11:
            s["freq"], s["bw"], s["sf"], s["cr"] = struct.unpack_from("<IIBB", p, 1)
            if len(p) > 11:
                s["repeat"] = p[11]
            return [bytes([0])]
        if cmd == 12:
            s["tx"] = struct.unpack_from("<b", p, 1)[0]
            return [bytes([0])]
        if cmd == 14:
            s["lat"], s["lon"] = struct.unpack_from("<ii", p, 1)
            return [bytes([0])]
        if cmd == 7:
            return [bytes([0])]
        return [bytes([1, 1])]

    def _serve(self, conn):
        with conn:
            buf = b""
            while True:
                try:
                    data = conn.recv(1024)
                except OSError:
                    return
                if not data:
                    return
                buf += data
                while len(buf) >= 3:
                    n = struct.unpack("<H", buf[1:3])[0]
                    if len(buf) < 3 + n:
                        break
                    payload, buf = buf[3:3 + n], buf[3 + n:]
                    out = self._reply(payload)
                    if self.push_first:  # an unrelated push frame first: must be skipped
                        out = [bytes([0x88, 1, 2, 3])] + out
                    for f in out:
                        conn.sendall(b">" + struct.pack("<H", len(f)) + f)


@pytest.fixture
def node(env):
    """A FakeNode wired in as the app's own proxy listener."""
    actions, paths, runner, clock = env
    fake = FakeNode()
    text = paths.proxy_conf.read_text().replace("127.0.0.1:5991", f"127.0.0.1:{fake.port}")
    paths.proxy_conf.write_text(text)
    runner.replies[("systemctl", "is-active", "meshcore-proxy.service")] = (0, "active")
    return fake
