# cardputerzero-meshcore-node

A MeshCore node for the M5Stack CardputerZero with the Cap LoRa-1262, as one `.deb`:

- **the node**: the native Linux build of MeshCore (`meshcore-node.service`), Bluetooth LE for the
  MeshCore phone apps and a local TCP port for other programs;
- **meshcore-proxy** (`meshcore-proxy.service`), unchanged, so several apps (MeshTerm, Home
  Assistant, monitoring) can use the node at once, each through its own access port;
- **a launcher tile, "MeshCore Node"**, in the look of the launcher's own Settings (blue instead of
  orange): turn the node, Bluetooth and the proxy on and off, pair a phone (the six-digit code is
  shown large on the screen), and add, change and remove access ports with their permissions and
  an optional list of allowed addresses. Every row has a one-line explanation and every top-level
  item a longer page in plain words.

Status: version 0.1.0, built for the CardputerZero's own app store. Screens: `docs/screens/`.

## How it works

```
launcher tile  --(unix socket, group meshcore-settings)-->  helper (root, socket-activated)
                                                              |-- systemctl: node, proxy
                                                              |-- /etc/meshcore/meshcore.conf   (ble, ble_pairing)
                                                              |-- /etc/meshcore-proxy/config.yaml (access ports)
                                                              |-- BlueZ (Pairable, 2-minute window)
                                                              `-- nftables table inet cardputerzero_meshcore_node
```

The helper is a small Python program that does only the actions in `meshcore_node/actions.py`,
each a fixed function with validated input: there is no command runner and no shell. The tile
needs no sudo. The allowed-address list of an access port is enforced by nftables (the proxy has
no such setting): per port with a non-empty list, accept the listed addresses and reject the
rest; an empty list is no rule. Ports are bound to loopback and this version does not offer
opening one to the network.

## What the package puts on the device

| Path | What |
|---|---|
| `/usr/lib/cardputerzero-meshcore-node/` | `meshcore-node`, `meshcore-proxy`, `cap-lora-1262` (Cap power), the Python package `meshcore_node/`, `VENDORED` (commits and sha256 of the two binaries) |
| `/usr/bin/cardputerzero-meshcore-node` | the tile's launcher script |
| `/usr/lib/systemd/system/` | `meshcore-node.service`, `meshcore-proxy.service`, `cardputerzero-meshcore-helper.{socket,service}`, `cardputerzero-meshcore-nft.service` (loads the firewall table at boot) |
| `/usr/share/APPLaunch/` | the `.desktop` file and icon |
| `/etc/meshcore/meshcore.conf`, `/etc/meshcore-proxy/config.yaml` | created by postinst **only if missing**; never dpkg conffiles, never overwritten |

`/var/lib/meshcore` (the node's identity) is never touched by remove or purge. Users `meshcore`
and `meshcore-proxy` are created if missing; the launcher's user is added to the group
`meshcore-settings`. The package `Conflicts:` and `Replaces:` `meshcore-companion`.

## Build

```sh
build/build-node.sh <MeshCore checkout at the commit in build/binaries.json> <out>   # podman, Debian trixie arm64
build/build-proxy.sh <meshcore-proxy checkout at 90a39c1> <out>                      # Go, cross-build
python3 build/build_deb.py --node <out>/meshcore-node --proxy <out>/meshcore-proxy --out dist
```

`build_deb.py` refuses binaries whose sha256 differs from `build/binaries.json`. Nothing is
compiled on the device.

## Test

```sh
python3 -m pytest tests            # helper: every action, and the inputs it must refuse
python3 sandbox/walk.py            # tile + helper with a pretend system; PNGs in docs/screens/
```

## Licences

The code in this repository: Apache-2.0 (`LICENSE`). Shipped unchanged: MeshCore (MIT) and
meshcore-proxy (Apache-2.0); see `NOTICE` and `licenses/`. Not affiliated with or endorsed by the
MeshCore project or M5Stack.
