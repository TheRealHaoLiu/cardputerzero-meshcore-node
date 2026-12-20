# cardputerzero-meshcore-node

## What you need

- A CardputerZero and the Cap LoRa-1262 (the LoRa radio that sits on its header).
- The Cap's antenna attached before the node transmits. Transmitting without an antenna can
  damage the radio.
- A phone with the MeshCore app, if you want to chat from it.

## First steps on the device

1. Seat the Cap and attach the antenna, then open the **MeshCore Node** tile. The node starts by
   itself after install and at every boot. The first page, **Status**, shows whether the node
   runs and whether the Cap answers.
2. **Radio.** The app has no region presets: you type the frequency, bandwidth, spreading factor
   and coding rate yourself (ENTER for Settings, then Node, then Radio). A fresh install starts at
   869.618 MHz, BW 62.5, SF8, CR5. Set the values your local mesh uses; the node hears no one
   until they match. Each change shows the old and new value and asks first.
3. **Name.** Settings, Node, Name: the name other nodes see in your adverts.
4. **Pair a phone.** Settings, Bluetooth, Pair new phone. Pairing stays open for 2 minutes. By
   default a six-digit code appears on the screen: type it on the phone when it asks. (The other
   method, under Pairing method, only asks the phone to confirm.)

You are responsible for using only the frequencies and transmit power that are allowed where you
are. The app does not check them for your country.

This package cannot be installed together with the store's "MeshCore Companion" app: both drive
the same radio, so this package declares a conflict with it.

A MeshCore node for the M5Stack CardputerZero with the Cap LoRa-1262, as one `.deb`:

- **the node**: the native Linux build of MeshCore (`meshcore-node.service`), Bluetooth LE for the
  MeshCore phone apps and its own TCP port on loopback (127.0.0.1:5990) for the proxy;
- **meshcore-proxy** (`meshcore-proxy.service`), unchanged, so several apps (MeshTerm, Home
  Assistant, monitoring) can use the node at once, each through its own TCP port;
- **a statistics recorder** (`cardputerzero-meshcore-sampler.service`): a row of the node's
  numbers once a minute, written to the SD card every 10 minutes, kept 7 days by default;
- **a Cap watcher** (`cardputerzero-meshcore-capwatch.service`): while the node runs it reads the
  Cap's I/O expander every 2 seconds and, by default, stops the node (and its 5 V) when the Cap
  is pulled off; by default a **seat watcher** (`cardputerzero-meshcore-capseat.service`, started
  only then) turns the node on again when a Cap LoRa-1262 is seated;
- **a launcher tile, "MeshCore Node"**, in the look of the launcher's own Settings (blue instead of
  orange). It opens on **Status** (name, key, firmware, running or stopped, Cap, radio, Bluetooth,
  network); left and right page through **Signal, Traffic, Packet types, Airtime, Mesh, Clients
  and System**; ENTER opens **Settings**: Node (name, radio, TX power, position, send advert),
  Bluetooth (pairing, with the six-digit code large on the screen), Network (ports, who may use
  them and from where, the metrics port), Statistics, Service, and Help. Every row has a one-line
  explanation and every section a longer page in plain words.

Status: version 0.3.0, built for the CardputerZero's own app store. Screens: `docs/screens/`.

0.3.0-1: **the node comes back with the Cap, and emoji show in the tile.** "When the Cap is
removed" has a third value, *Turn off, on again when back*, and it is the default on a fresh install
(an existing settings file keeps what it has). Names with emoji (node, contacts, channels, the name
editor) are drawn in colour from Noto Color Emoji (`fonts-noto-color-emoji`, a new dependency, as
is `gpiod`); without the font they show as an empty box, as before. Node and proxy binaries are
the ones of 0.2.3-1.

0.2.3-1: the node can transmit. The start time was read after the clock in `millis()`/`micros()`,
so the first call underflowed and the first transmit time lay about 584,000 years ahead; the start
time is now read before the clock (node commit `093b7b90`). Nothing else changed from 0.2.2-1.

## How it works

```
launcher tile --(unix socket, group meshcore-settings)--> helper (root, socket-activated)
      |                                                     |-- systemctl: node, proxy, recorder
      |                                                     |-- /etc/meshcore/meshcore.conf       (ble, ble_pairing)
      |                                                     |-- /etc/meshcore-proxy/config.yaml   (ports, metrics port)
      |                                                     |-- /etc/cardputerzero-meshcore-node/settings.json
      |                                                     |-- BlueZ (Pairable, 2-minute window)
      |                                                     |-- nftables table inet cardputerzero_meshcore_node
      |                                                     `-- the node, through the proxy on 127.0.0.1:5991
      `-- reads /var/lib/cardputerzero-meshcore-node/app.db (graphs; read only)

recorder (user meshcore-stats) -- once a minute: node stats via 5991, proxy metrics, path store,
                                  unit states, node CPU and memory, battery, Cap --> app.db
```

The helper is a small Python program that does only the actions in `meshcore_node/actions.py`,
each a fixed function with validated input: there is no command runner and no shell. The tile
needs no sudo.

**Ports.** Each port has a number, permissions (Read only, Chat, Manage contacts, Full control)
and where it can be reached from: *This device only* (the proxy binds 127.0.0.1) or the network
interfaces you tick (the proxy binds 0.0.0.0 and the app's nftables table accepts the port only
from loopback and those interfaces, rejecting it everywhere else, IPv6 included). *Allowed from*
narrows network traffic to listed addresses; loopback always passes. The metrics port works the
same way (9091, this device only by default). Ports 5990 (the node) and 5991 (this app's own
proxy port: full control without private-key export or factory reset) are hidden and refused.
The companion protocol has no password: open a port only on a network you trust.

**Node settings** go to the node through the app's port, never to the private key or factory
reset. Each change shows the old and new value and asks first. A radio change is applied by the
firmware at once (no restart) and is shown with a warning: the node hears no one until the
other nodes match. The position shows only as *Set* or *Not set*; its numbers appear on its own
page and are never stored, logged or recorded.

**The Cap.** The node's start turns the Cap's 5 V on and checks the expander. On this device the
expander (0x43) and the clock chip (0x32) refuse every transfer for about 85 ms at the start of each
wall-clock second, so a single read fails about 1 time in 10 with the Cap seated; the start check
therefore reads the ID up to 3 times, 0.3 s apart (and retries the three register writes the same
way). With no Cap it turns the 5 V off again after about 0.8 s, the start fails once and systemd
does not retry (exit status 3, `RestartPreventExitStatus`); a node that crashes with the Cap on is
restarted as before. While the node runs, the watcher reads only the expander, once every 2 seconds
in the middle of a second (at 2k + 0.5 s on the wall clock), and after a miss reads once more
0.3 s later, which cannot fall in the same window. Three failed looks in a row (about 6 seconds)
either stop the node (*Turn off, on again when back*, the default, or *Turn off and stay off*) or, with *Keep running*, nothing:
that setting makes the watcher read nothing at all and the tile says *Not watched*. The watcher
never reads the clock chip. The journal gets one line an hour with the looks made, the misses the
recheck recovered and the failed looks.
Nothing reads the 5 V switch, because that read fails often on this hardware:
`cap-lora-1262` records each write to it in `/run/cardputerzero-meshcore-node/ext5v.json` and the
tile and the recorder read that file. `cap-lora-1262 check` reads the expander's ID and changes
nothing.

**The seat watcher.** With *Turn off, on again when back* the Cap watcher, when it stops the node,
first starts `cardputerzero-meshcore-capseat.service` (not enabled, wanted by nothing else). With
the node and the 5 V off the expander is silent, so the seat watcher reads the radio's BUSY and
DIO1 lines (numbers and chip from `/etc/meshcore/meshcore.conf`: `lora_busy`, `lora_dio_1`,
`gpio_chip`; today 22, 23, `/dev/gpiochip0`) with `gpioget` and a weak pull-up, once a second:
a seated Cap pulls both low, an empty header leaves both high (measured 2026-12-20; a Cap
LoRa-1262 and a CC1101 Cap read the same). No I2C, no other pin (a request on GPIO 9 would take it
out of SPI, and the code refuses the SPI pins). It must see the header **empty twice in a row, then
a Cap seated three times in a row**; only then does it release the lines with the bias off and run
`systemctl start meshcore-node`, whose start step turns the 5 V on and checks the ID. If that
refuses (another Cap: the 5 V is off again at once) it goes back to waiting for an empty header, so
a Cap that stays seated is tried once. It ends when the node runs, when the setting changes away
from *on again when back*, or when the node is turned off by hand (tile or `systemctl`). It is not
started at boot. The journal gets one line for each change of state and nothing periodic; the tile
shows "Cap removed. Turns on when it is back.", "Cap is on. Take it off and seat it again." or
"Another Cap is on. The node stays off." from `cap.json`.

**Emoji.** Free text (node name, contact and channel names, the name editor) goes through
`meshcore_node/emoji.py`: it splits the string into plain runs and emoji clusters (variation
selectors, skin tones, joined sequences, flag pairs and keycaps stay together), draws each cluster
from Noto Color Emoji (one 109 px bitmap size, scaled to 1.2 times the text size and cached) and
measures with the same code, so nothing overlaps or clips. No font, or no glyph: the empty box.
Typing emoji is still impossible on the keyboard; the ones already in a name are kept.

**Statistics.** One row a minute in SQLite (`/var/lib/cardputerzero-meshcore-node/app.db`,
meshcore-stats:meshcore-settings, 0640 in a 2750 directory), held in memory and written in one
transaction every 10 minutes and on a clean stop; rows older than *Keep for* (1, 7, 30 or 90 days)
are deleted once a day. *Record statistics* off stops and disables the recorder; the graphs then
say "Recording is off".

## Upgrading from 0.1.0

The upgrade keeps every existing port exactly (number, permissions, cursor group, flags) and
adds none of yours. It moves the node to 127.0.0.1:5990 (`tcp_port` in
`/etc/meshcore/meshcore.conf`, the proxy's `upstream`) and adds the app's own listener on 5991.
Before it changes a file it copies it to `<name>.pre-0.2.0`. It runs once: a second run changes
nothing. Files it does not recognise are left as they are, with a warning; the node and the
existing ports keep working.

## What the package puts on the device

| Path | What |
|---|---|
| `/usr/lib/cardputerzero-meshcore-node/` | `meshcore-node`, `meshcore-node-start` (refuses to start without the Cap), `meshcore-proxy`, `cap-lora-1262` (Cap power and check), the Python package `meshcore_node/`, `VENDORED` (commits and sha256 of the two binaries) |
| `/usr/bin/cardputerzero-meshcore-node` | the tile's launcher script |
| `/usr/lib/systemd/system/` | `meshcore-node.service`, `meshcore-proxy.service` (requires the firewall unit), `cardputerzero-meshcore-helper.{socket,service}`, `cardputerzero-meshcore-nft.service` (the firewall table), `cardputerzero-meshcore-sampler.service`, `cardputerzero-meshcore-capwatch.service` (runs with the node), `cardputerzero-meshcore-capseat.service` (started by the watcher; not enabled) |
| `/usr/share/APPLaunch/` | the `.desktop` file and icon |
| `/etc/meshcore/meshcore.conf`, `/etc/meshcore-proxy/config.yaml` | created by postinst **only if missing**; never dpkg conffiles, never overwritten |
| `/etc/cardputerzero-meshcore-node/settings.json` | the app's own settings (reach, allowed-from, Cap policy, statistics); written by the helper |
| `/var/lib/cardputerzero-meshcore-node/` | the statistics store |

A fresh install has one port, 5000, this device only, full control. `/var/lib/meshcore` (the
node's identity), the statistics and every settings file are never touched by remove or purge.
Users `meshcore`, `meshcore-proxy` and `meshcore-stats` are created if missing; the launcher's
user is added to the group `meshcore-settings`. The package `Conflicts:` and `Replaces:`
`meshcore-companion`.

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
python3 -m pytest tests                  # helper actions, network model, migration, node settings
                                         # (fake companion endpoint), Cap watcher (fake I2C), seat watcher (fake pins), emoji, store
python3 sandbox/walk.py                  # tile + helper + pretend node; PNGs in docs/screens/
tests/nft-container-check.sh             # generated ruleset through nft -c -f (and a broken one)
tests/run-container-upgrade.sh dist IMG  # 0.1.0 -> 0.2.0 upgrade, fresh install, Cap, store (systemd container)
tests/run-container-upgrade-021.sh dist IMG  # 0.2.0 -> 0.2.1 upgrade: settings.json byte-identical, same listeners
tests/run-container-upgrade-022.sh dist IMG  # 0.2.1 -> 0.2.2 upgrade, and a fresh 0.2.2 install
```

## Licences

The code in this repository: Apache-2.0 (`LICENSE`). Shipped unchanged: MeshCore (MIT) and
meshcore-proxy (Apache-2.0); see `NOTICE` and `licenses/`. Not affiliated with or endorsed by the
MeshCore project or M5Stack.
