"""The app's own settings, `/etc/cardputerzero-meshcore-node/settings.json` (root writes it, anyone
may read it: it holds no secret and no position).

    {"ports":   {"<listener name>": {"reach": ["wlan0"], "allowed": ["192.168.1.0/24"]}},
     "metrics": {"reach": [], "allowed": []},
     "cap_removed": "restore", "record": true, "keep_days": 7}

`reach` is a list of network interfaces (empty: this device only); `allowed` narrows network
traffic to those addresses (empty: anyone on the listed interfaces). The proxy has no setting for
either, so the firewall table (nft.py) enforces them. Anything that does not validate is dropped
on read, so a hand-edited file cannot widen what the app opens.
"""

import json
from typing import Any, Dict

from . import validate
from .atomic import write_atomic
from .config import CAP_POLICIES, DEFAULT_CAP_POLICY, DEFAULT_KEEP_DAYS, KEEP_DAYS, Paths


def _access(raw: object) -> Dict[str, Any]:
    out = {"reach": [], "allowed": []}
    if isinstance(raw, dict):
        try:
            out["reach"] = validate.ifnames(raw.get("reach", []))
        except validate.Invalid:
            pass
        try:
            out["allowed"] = validate.addresses(raw.get("allowed", []))
        except validate.Invalid:
            pass
    return out


def defaults() -> Dict[str, Any]:
    return {"ports": {}, "metrics": {"reach": [], "allowed": []}, "cap_removed": DEFAULT_CAP_POLICY,
            "record": True, "keep_days": DEFAULT_KEEP_DAYS}


def load(paths: Paths) -> Dict[str, Any]:
    out = defaults()
    try:
        raw = json.loads(paths.settings.read_text())
    except (FileNotFoundError, ValueError):
        return out
    if not isinstance(raw, dict):
        return out
    ports = raw.get("ports")
    if isinstance(ports, dict):
        out["ports"] = {k: _access(v) for k, v in ports.items() if isinstance(k, str)}
    out["metrics"] = _access(raw.get("metrics"))
    if raw.get("cap_removed") in CAP_POLICIES:
        out["cap_removed"] = raw["cap_removed"]
    if isinstance(raw.get("record"), bool):
        out["record"] = raw["record"]
    if type(raw.get("keep_days")) is int and raw["keep_days"] in KEEP_DAYS:
        out["keep_days"] = raw["keep_days"]
    return out


def save(paths: Paths, data: Dict[str, Any]) -> None:
    # Drop empty port entries so the file stays small and readable.
    ports = {k: v for k, v in sorted(data["ports"].items()) if v.get("reach") or v.get("allowed")}
    out = dict(data, ports=ports)
    write_atomic(paths.settings, json.dumps(out, indent=2, sort_keys=True) + "\n", 0o644)


def access(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    return data["ports"].get(name) or {"reach": [], "allowed": []}
