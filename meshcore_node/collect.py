"""What the Status and stats pages show, gathered from where it lives (the Hands-on feedback table):

- the node, through the app's own proxy listener: self info (no position), device info, the three
  stats frames, battery and storage, and (on request) the contacts by type and name;
- the proxy's metrics (Prometheus text on the metrics port);
- the proxy's path store (`paths.json`): nodes heard, with SNR, RSSI, hops and time;
- systemd: unit states, the node's restarts and main PID; /proc: the node's CPU and memory;
- the battery gauge (`bq27220-0`), the 5 V state file written by cap-lora-1262 and the Cap watcher's state file;
- `ss`: the peers of each TCP port; BlueZ: connected phones.

Used by the helper (live view, as root) and by the sampler (once a minute, as its own user).
Every source may be missing: its keys are then left out. Nothing here reads a position.
"""

import json
import os
import re
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import companion, proxycfg
from .config import (CAPWATCH_UNIT, HELPER_UNIT, NODE_UNIT, PROXY_UNIT, SAMPLER_UNIT, Paths)

Runner = Callable[..., Tuple[int, str]]
UNITS = {"node": NODE_UNIT, "proxy": PROXY_UNIT, "bluetooth": "bluetooth.service",
         "helper": HELPER_UNIT, "sampler": SAMPLER_UNIT, "capwatch": CAPWATCH_UNIT}
_METRIC = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([^}]*)\})?\s+([-+0-9.eE]+|NaN|\+Inf|-Inf)\s*$')
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
WANTED_METRICS = ("meshcore_upstream_connected", "meshcore_upstream_reconnects_total",
                  "meshcore_downstream_active_sessions", "meshcore_cursor_unread_messages",
                  "meshcore_rf_packets_total", "meshcore_rf_channel_packets_total",
                  "meshcore_path_store_contacts")


# -- the node --------------------------------------------------------------------------------

def node(paths: Paths, with_contacts: bool = False, timeout: float = 4.0) -> Dict[str, Any]:
    host, port = proxycfg.tool_endpoint(paths)
    if not port:
        return {"node_error": "the app's proxy listener is missing"}
    out: Dict[str, Any] = {}
    try:
        with companion.Conn(host, port, timeout) as c:
            out["self"] = companion.app_start(c)
            out["device"] = companion.device_query(c)
            out["stats"] = companion.stats(c)
            out["storage"] = companion.batt_storage(c)
            if with_contacts:
                out["contacts"] = companion.contacts(c)
    except companion.NodeError as exc:
        out["node_error"] = str(exc)
    except OSError as exc:
        out["node_error"] = str(exc)
    return out


def contact_counts(contacts: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {"total": len(contacts), "repeater": 0, "room": 0, "companion": 0, "sensor": 0}
    for c in contacts:
        if c["type"] in counts:
            counts[c["type"]] += 1
    return counts


# -- the proxy -------------------------------------------------------------------------------

def parse_metrics(text: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {"rf_payload": {}, "rf_route": {}, "sessions": {}, "unread": {},
                           "channels": {}}
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        m = _METRIC.match(line)
        if not m or m.group(1) not in WANTED_METRICS:
            continue
        labels = dict(_LABEL.findall(m.group(3) or ""))
        try:
            v = float(m.group(4))
        except ValueError:
            continue
        name = m.group(1)
        if name == "meshcore_upstream_connected":
            out["upstream_connected"] = v == 1
        elif name == "meshcore_upstream_reconnects_total":
            out["reconnects"] = int(v)
        elif name == "meshcore_path_store_contacts":
            out["paths"] = int(v)
        elif name == "meshcore_downstream_active_sessions":
            out["sessions"][labels.get("listener", "?")] = int(v)
        elif name == "meshcore_cursor_unread_messages":
            out["unread"][labels.get("cursor_group", "?")] = int(v)
        elif name == "meshcore_rf_packets_total":
            pt, rt = labels.get("payload_type", "other"), labels.get("route_type", "other")
            out["rf_payload"][pt] = out["rf_payload"].get(pt, 0) + int(v)
            out["rf_route"][rt] = out["rf_route"].get(rt, 0) + int(v)
        elif name == "meshcore_rf_channel_packets_total":
            out["channels"][labels.get("status", "?")] = int(v)
    return out


def proxy(paths: Paths, timeout: float = 2.0) -> Dict[str, Any]:
    url = proxycfg.metrics_url(paths)
    if not url:
        return {}
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # loopback, our own config
            return parse_metrics(r.read(1 << 20).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return {}


def heard(paths: Paths, names: Optional[Dict[str, str]] = None, n: int = 5,
          now: Optional[float] = None) -> List[Dict[str, Any]]:
    """The ``n`` nodes heard last: name (or key prefix), SNR (dB), RSSI, hops, seconds ago.
    The SNR is the last hop's: it describes the node itself only when hops is 0."""
    try:
        recs = json.loads(paths.proxy_paths.read_text()).get("records", [])
    except (OSError, ValueError, AttributeError):
        return []
    now = time.time() if now is None else now
    recs = [r for r in recs if isinstance(r, dict) and isinstance(r.get("recv_timestamp"), int)
            and (r.get("last_snr") or r.get("last_rssi"))]  # 0/0: a path from a query, not heard
    recs.sort(key=lambda r: r["recv_timestamp"], reverse=True)
    out = []
    for r in recs[:n]:
        key = str(r.get("pub_key_hex", ""))
        pl = int(r.get("path_len", 0))
        out.append({"name": (names or {}).get(key) or key[:8], "snr": int(r.get("last_snr", 0)) / 4.0,
                    "rssi": int(r.get("last_rssi", 0)), "hops": None if pl == 0xFF else pl & 63,
                    "ago": max(0, int(now - r["recv_timestamp"]))})
    return out


# -- the system ------------------------------------------------------------------------------

def units(run: Runner) -> Dict[str, bool]:
    names = list(UNITS.values())
    rc, out = run(["systemctl", "is-active", *names])
    states = out.split()
    return {k: (states[i] == "active" if i < len(states) else False) for i, k in enumerate(UNITS)}


def node_unit(run: Runner) -> Dict[str, Any]:
    rc, out = run(["systemctl", "show", NODE_UNIT, "-p", "MainPID,NRestarts,Result,ExecMainStatus,"
                   "ActiveState,UnitFileState"])
    props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    def num(k: str) -> int:
        try:
            return int(props.get(k, "0"))
        except ValueError:
            return 0
    return {"pid": num("MainPID"), "restarts": num("NRestarts"), "result": props.get("Result", ""),
            "exit_status": num("ExecMainStatus"), "active": props.get("ActiveState", ""),
            "enabled": props.get("UnitFileState", "") == "enabled"}


def process(pid: int, proc: str = "/proc") -> Dict[str, Any]:
    """CPU ticks (user + system) and resident memory of the node's process."""
    if pid <= 0:
        return {}
    try:
        with open(f"{proc}/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        ticks = int(fields[11]) + int(fields[12])
        rss_kb = 0
        with open(f"{proc}/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
        return {"cpu_ticks": ticks, "rss_kb": rss_kb, "hz": os.sysconf("SC_CLK_TCK")}
    except (OSError, ValueError, IndexError):
        return {}


def battery(paths: Paths) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, name, scale in (("percent", "capacity", 1), ("volts", "voltage_now", 1e-6)):
        try:
            out[key] = round(int((paths.battery / name).read_text().strip()) * scale, 2)
        except (OSError, ValueError):
            pass
    try:
        out["status"] = (paths.battery / "status").read_text().strip()
    except OSError:
        pass
    return out


def cap(paths: Paths) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    try:
        out.update(json.loads(paths.cap_state.read_text()))
    except (OSError, ValueError):
        pass
    try:
        on = json.loads(paths.ext5v_state.read_text())["on"]
        if isinstance(on, bool):
            out["power"] = on
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def peers(run: Runner, ports: List[int]) -> Dict[int, List[str]]:
    """Connected peers of each port, from `ss` (no root needed)."""
    rc, out = run(["ss", "-Htn", "state", "established"])
    res: Dict[int, List[str]] = {p: [] for p in ports}
    if rc != 0:
        return res
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        local, peer = parts[-2], parts[-1]
        try:
            lport = int(local.rsplit(":", 1)[1])
        except (IndexError, ValueError):
            continue
        if lport in res:
            res[lport].append(peer.rsplit(":", 1)[0].strip("[]"))
    return res


def bluetooth(run: Runner) -> List[str]:
    """Names of the devices connected over Bluetooth (BlueZ)."""
    rc, out = run(["busctl", "--json=short", "call", "org.bluez", "/",
                   "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"])
    if rc != 0:
        return []
    try:
        objs = json.loads(out)["data"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return []
    names = []
    for props in objs.values():
        dev = props.get("org.bluez.Device1") if isinstance(props, dict) else None
        if dev and dev.get("Connected", {}).get("data") is True:
            names.append(str(dev.get("Alias", dev.get("Name", {})).get("data", "?")))
    return sorted(names)


# -- one sample for the store ----------------------------------------------------------------

def sample(paths: Paths, run: Runner, with_contacts: bool, prev: Optional[Dict[str, Any]] = None,
           now: Optional[float] = None) -> Dict[str, Any]:
    """One row of numbers (short keys; see store.py). ``prev`` is the last call's process
    reading, for the CPU share."""
    now = time.time() if now is None else now
    row: Dict[str, Any] = {}
    n = node(paths, with_contacts)
    st = n.get("stats", {})
    for k, key in (("nf", "noise_floor"), ("rssi", "last_rssi"), ("snr", "last_snr"),
                   ("txa", "tx_air_s"), ("rxa", "rx_air_s"), ("up", "uptime_s"), ("q", "queue"),
                   ("errf", "err_flags"), ("rx", "recv"), ("tx", "sent"), ("rxf", "recv_flood"),
                   ("rxd", "recv_direct"), ("txf", "sent_flood"), ("txd", "sent_direct"),
                   ("rxe", "recv_errors")):
        if key in st:
            row[k] = st[key]
    if "storage" in n:
        row["stu"] = n["storage"]["storage_used_kb"]
    if "contacts" in n:
        cc = contact_counts(n["contacts"])
        row.update({"ct": cc["total"], "crep": cc["repeater"], "croom": cc["room"],
                    "ccomp": cc["companion"], "csens": cc["sensor"]})
    px = proxy(paths)
    if px:
        row["pup"] = int(bool(px.get("upstream_connected")))
        row["prc"] = px.get("reconnects", 0)
        row["rft"] = px["rf_payload"]
        row["rfr"] = px["rf_route"]
        row["chk"], row["chu"] = px["channels"].get("known", 0), px["channels"].get("unknown", 0)
        row["sess"] = px["sessions"]
    u = units(run)
    row["u"] = {k: int(v) for k, v in u.items()}
    nu = node_unit(run)
    row["nr"] = nu["restarts"]
    pr = process(nu["pid"])
    if pr:
        row["rss"] = pr["rss_kb"]
        if prev and prev.get("pid") == nu["pid"] and now > prev["t"]:
            row["cpu"] = round(100.0 * (pr["cpu_ticks"] - prev["cpu_ticks"]) / pr["hz"] / (now - prev["t"]), 2)
        row["_proc"] = {"pid": nu["pid"], "cpu_ticks": pr["cpu_ticks"], "t": now}
    b = battery(paths)
    if "percent" in b:
        row["bat"] = b["percent"]
    if "volts" in b:
        row["batv"] = b["volts"]
    c = cap(paths)
    if "power" in c:
        row["v5"] = int(c["power"])
    if c.get("cap"):
        row["cap"] = int(c["cap"] == "attached")
    return row
