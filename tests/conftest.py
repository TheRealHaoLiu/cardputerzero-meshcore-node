import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meshcore_node.actions import Actions  # noqa: E402
from meshcore_node.config import Paths  # noqa: E402

PROXY_YAML = """\
upstream:
  type: tcp
  address: "127.0.0.1:5000"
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
"""
NODE_CONF = """\
# MeshCore on the CardputerZero
spi_dev = /dev/spidev0.1
ble_pairing = justworks
lora_nss = -1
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


@pytest.fixture
def env(tmp_path):
    paths = Paths(node_conf=tmp_path / "meshcore.conf", proxy_conf=tmp_path / "proxy.yaml",
                  state_dir=tmp_path / "state", run_dir=tmp_path / "run")
    paths.node_conf.write_text(NODE_CONF)
    paths.proxy_conf.write_text(PROXY_YAML)
    runner = FakeRunner()
    clock = {"t": 1000.0}
    actions = Actions(paths, runner, now=lambda: clock["t"])
    return actions, paths, runner, clock
