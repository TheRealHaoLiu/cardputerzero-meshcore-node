# Store listing draft

**Every value in `app-builder.draft.json` is a proposal awaiting Hao. Nothing has been submitted
to the CardputerZero store, the portal or anyone.** The file is named `.draft.json` on purpose,
so that `czdev` does not pick it up; rename it to `app-builder.json` only when the listing is
approved.

Open points in the draft:

- `share_code` is an empty string. The code (4 letters or digits, unique store-wide) is Hao's pick.
- Title, summary, categories (Radio & Comms, Hardware & IoT), licence, permissions (network,
  additional_hardware, background_service true; the other four false) and author are the
  proposal from `../../docs/MESHCORE-STORE-PUBLISH-PLAN.md`, decision 4.
- Unit names and services running as root still fail the store's other checks (plan, B1 and B2);
  this file does not change that.

Checked with the store's `store_meta_policy.py` (2026-12-20), on a `meta.json` made from this
draft: the only error is the missing share code; with a made-up code it reports no errors. One
advice line: no `locales`.

## Screenshots (320x170, made-up data from `sandbox/walk.py`)

| File | Shows |
|---|---|
| `screenshots/01-status.png` | Status page: name, key, firmware, running, Cap, radio, Bluetooth, ports |
| `screenshots/02-settings-menu.png` | The Settings menu: Node, Bluetooth, Network, Statistics, Service |
| `screenshots/03-bluetooth.png` | Settings, Bluetooth: use Bluetooth, pairing method, pair a new phone |
| `screenshots/04-network.png` | Settings, Network: TCP ports and where each can be reached from |
| `screenshots/05-signal-statistics.png` | The Signal page: noise floor, RSSI and SNR graphs |
| `screenshots/06-service.png` | Settings, Service: node on or off, start at boot, when the Cap is removed |

Each was looked at before it was chosen: no position, key, pairing code, network address or real
node name. The images are copies of files in `docs/screens/`; they come from the sandbox, not
from a device.
