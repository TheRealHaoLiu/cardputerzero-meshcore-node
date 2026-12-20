"""Fixed names and paths. The helper takes a :class:`Paths` so tests can point it elsewhere."""

import dataclasses
from pathlib import Path

PACKAGE = "cardputerzero-meshcore-node"
NODE_UNIT = "meshcore-node.service"
PROXY_UNIT = "meshcore-proxy.service"
NFT_UNIT = "cardputerzero-meshcore-nft.service"
CAPWATCH_UNIT = "cardputerzero-meshcore-capwatch.service"
SAMPLER_UNIT = "cardputerzero-meshcore-sampler.service"
HELPER_UNIT = "cardputerzero-meshcore-helper.socket"
NFT_TABLE = "cardputerzero_meshcore_node"
SOCKET_PATH = "/run/cardputerzero-meshcore-node/helper.sock"
SOCKET_GROUP = "meshcore-settings"

ROLES = ("observer", "chat", "operator", "admin")  # read only, chat, manage contacts, full control
PORT_MIN, PORT_MAX = 1024, 65535
# The node's own companion port: loopback, reserved, set in the node's settings (tcp_port). It
# was 5000 up to 0.1.0; 0.2.0 moves it off 5000 so 5000 is free for the port MeshCore apps expect.
NODE_PORT = 5990
LEGACY_NODE_PORT = 5000
# The proxy listener of this app (helper and sampler): loopback, full control without
# private-key export or factory reset. Hidden in the app and refused as a port number.
TOOL_PORT = 5991
TOOL_LISTENER = "cardputerzero-tool"
RESERVED_PORTS = (NODE_PORT, TOOL_PORT)
DEFAULT_PORT = 5000  # a fresh install's one port: this device only, full control
DEFAULT_METRICS_PORT = 9091
PAIR_SECONDS = 120
PAIRING_METHODS = ("passkey", "justworks")
ADAPTER = "hci0"

KEEP_DAYS = (1, 7, 30, 90)
DEFAULT_KEEP_DAYS = 7
CAPSEAT_UNIT = "cardputerzero-meshcore-capseat.service"
# When the Cap is removed: turn off and come back when it does / turn off and stay off / keep running.
CAP_POLICIES = ("restore", "stop", "keep")
DEFAULT_CAP_POLICY = "restore"
NO_CAP_EXIT = 3  # the node's exit status when its start found no Cap (no restart)


@dataclasses.dataclass(frozen=True)
class Paths:
    node_conf: Path = Path("/etc/meshcore/meshcore.conf")
    proxy_conf: Path = Path("/etc/meshcore-proxy/config.yaml")
    state_dir: Path = Path("/etc/cardputerzero-meshcore-node")  # the app's own settings
    run_dir: Path = Path("/run/cardputerzero-meshcore-node")  # pairing window, Cap state
    data_dir: Path = Path("/var/lib/cardputerzero-meshcore-node")  # app.db
    proxy_paths: Path = Path("/var/lib/meshcore-proxy/paths.json")
    sys_net: Path = Path("/sys/class/net")
    battery: Path = Path("/sys/class/power_supply/bq27220-0")

    @property
    def settings(self) -> Path:
        return self.state_dir / "settings.json"

    @property
    def store(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def cap_state(self) -> Path:
        return self.run_dir / "cap.json"

    @property
    def ext5v_state(self) -> Path:
        """What cap-lora-1262 last wrote to the 5 V switch ({"on": bool, "at": unix time}). The
        switch itself is never read: that read hits the internal expander and fails often."""
        return self.run_dir / "ext5v.json"
