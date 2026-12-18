"""Fixed names and paths. The helper takes a :class:`Paths` so tests can point it elsewhere."""

import dataclasses
from pathlib import Path

PACKAGE = "cardputerzero-meshcore-node"
NODE_UNIT = "meshcore-node.service"
PROXY_UNIT = "meshcore-proxy.service"
NFT_UNIT = "cardputerzero-meshcore-nft.service"
NFT_TABLE = "cardputerzero_meshcore_node"
SOCKET_PATH = "/run/cardputerzero-meshcore-node/helper.sock"
SOCKET_GROUP = "meshcore-settings"

ROLES = ("observer", "chat", "operator", "admin")  # read only, chat, manage contacts, full control
PORT_MIN, PORT_MAX = 1024, 65535
NODE_PORT = 5000  # the node's own companion port (the proxy's upstream)
METRICS_PORT = 9091  # the proxy's metrics port
RESERVED_PORTS = (NODE_PORT, METRICS_PORT)
PAIR_SECONDS = 120
PAIRING_METHODS = ("passkey", "justworks")
ADAPTER = "hci0"


@dataclasses.dataclass(frozen=True)
class Paths:
    node_conf: Path = Path("/etc/meshcore/meshcore.conf")
    proxy_conf: Path = Path("/etc/meshcore-proxy/config.yaml")
    state_dir: Path = Path("/etc/cardputerzero-meshcore-node")  # the allow-lists
    run_dir: Path = Path("/run/cardputerzero-meshcore-node")  # the pairing window's end time
