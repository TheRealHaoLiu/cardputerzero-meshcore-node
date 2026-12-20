"""The helper's actions. Each one is a fixed function; :data:`Actions.ACTIONS` is the whole list of
what a client can ask for, and :meth:`Actions.call` refuses anything else."""

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import appsettings, collect, companion, confile, nft, proxycfg, validate
from .atomic import write_atomic
from .config import (ADAPTER, CAPSEAT_UNIT, NODE_UNIT, NO_CAP_EXIT, PAIR_SECONDS, PAIRING_METHODS, PROXY_UNIT,
                     SAMPLER_UNIT, Paths)
from .system import Runner

_PASSKEY = re.compile(r"BLE: pairing code (\d{6})")
BLUEZ = "org.bluez"
ADAPTER_PATH = f"/org/bluez/{ADAPTER}"
RATE_WINDOW_S = 300


class ActionError(RuntimeError):
    pass


class Actions:
    def __init__(self, paths: Optional[Paths] = None, runner: Optional[Runner] = None,
                 now: Callable[[], float] = time.time) -> None:
        self.paths = paths or Paths()
        self.run = (runner or Runner()).run
        self.now = now
        self._hist: List[Tuple[float, Dict[str, int]]] = []  # packet counters, for per-minute rates
        self._proc: Optional[Dict[str, Any]] = None
        self.ACTIONS: Dict[str, Callable[..., Dict[str, Any]]] = {
            "status": self.status, "node_info": self.node_info,
            "node_running": self.node_running, "node_boot": self.node_boot,
            "node_restart": self.node_restart,
            "bluetooth": self.bluetooth, "pairing_method": self.pairing_method,
            "pair_open": self.pair_open, "pair_close": self.pair_close,
            "pair_status": self.pair_status,
            "interfaces": self.interfaces, "ports": self.ports, "port_add": self.port_add,
            "port_update": self.port_update, "port_remove": self.port_remove,
            "port_reach": self.port_reach, "allowed_set": self.allowed_set,
            "metrics_port": self.metrics_port, "metrics_reach": self.metrics_reach,
            "metrics_allowed": self.metrics_allowed, "nft_apply": self.nft_apply,
            "node_set_name": self.node_set_name, "node_set_radio": self.node_set_radio,
            "node_set_tx_power": self.node_set_tx_power, "node_position": self.node_position,
            "node_set_position": self.node_set_position, "node_send_advert": self.node_send_advert,
            "stats_live": self.stats_live, "stats_record": self.stats_record,
            "stats_keep": self.stats_keep, "cap_policy": self.cap_policy,
        }

    def call(self, cmd: object, args: Dict[str, Any]) -> Dict[str, Any]:
        fn = self.ACTIONS.get(cmd) if isinstance(cmd, str) else None
        if fn is None:
            raise validate.Invalid("unknown request")
        if not isinstance(args, dict):
            raise validate.Invalid("bad arguments")
        try:
            return fn(**args)
        except TypeError:
            raise validate.Invalid("bad arguments") from None

    # -- systemd ---------------------------------------------------------------

    def _unit(self, *argv: str) -> str:
        rc, out = self.run(["systemctl", *argv])
        if rc != 0:
            raise ActionError(f"systemctl {' '.join(argv)} failed: {out[:120]}")
        return out

    def _is_active(self, unit: str) -> bool:
        return self.run(["systemctl", "is-active", unit])[1].strip() == "active"

    def _is_enabled(self, unit: str) -> bool:
        return self.run(["systemctl", "is-enabled", unit])[1].strip() == "enabled"

    # -- status ----------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        """The quick state of every switch (polled every few seconds by the tile)."""
        conf = confile.read(self.paths.node_conf)
        st = appsettings.load(self.paths)
        nu = collect.node_unit(self.run)
        cap = collect.cap(self.paths)
        running = nu["active"] in ("active", "activating", "reloading")
        cap_text = "not checked"
        if nu["active"] == "active" and cap.get("cap") == "attached":
            cap_text = "attached"
        elif cap.get("cap") == "unwatched" and running:
            cap_text = "Not watched"
        elif not running and cap.get("cap") == "waiting" and cap.get("step") == "on":
            cap_text = "Cap removed. Turns on when it is back."
        elif not running and cap.get("cap") == "waiting":
            cap_text = "Cap is on. Take it off and seat it again."
        elif not running and cap.get("cap") == "other":
            cap_text = "Another Cap is on. The node stays off."
        elif cap.get("cap") == "missing" and cap.get("action") == "stopped the node":
            cap_text = "removed: node stopped"
        elif not running and nu["result"] == "exit-code" and nu["exit_status"] == NO_CAP_EXIT:
            cap_text = "not found at start"
        elif not running:
            cap_text = "not checked (5 V off)"
        return {
            "node_running": running, "node_boot": nu["enabled"], "node_restarts": nu["restarts"],
            "proxy_running": self._is_active(PROXY_UNIT),
            "bluetooth": conf.get("ble", "true").lower() != "false",
            "pairing_method": conf.get("ble_pairing", "justworks"),
            "cap": cap_text, "cap_power": cap.get("power"), "cap_policy": st["cap_removed"],
            "record": st["record"], "keep_days": st["keep_days"],
            "sampler_running": self._is_active(SAMPLER_UNIT),
        }

    def node_info(self) -> Dict[str, Any]:
        """The node's own view (name, key, firmware, radio; no position) and who is connected
        over Bluetooth. Slow: the tile asks for it on the Status page only."""
        info: Dict[str, Any] = {"connected": collect.bluetooth(self.run)}
        host, port = proxycfg.tool_endpoint(self.paths)
        if port and self._is_active(PROXY_UNIT):
            look = companion.look(host, port)
            if look is not None:
                info.update({k: look[k] for k in ("name", "public_key", "freq_mhz", "bw_khz", "sf", "cr",
                                                  "tx_power", "max_tx_power", "position_set",
                                                  "firmware", "build_date", "repeat") if k in look})
        return info

    # -- node ------------------------------------------------------------------

    def node_running(self, value: object) -> Dict[str, Any]:
        on = validate.boolean(value)
        if not on:
            # Turned off by hand: the seat watcher (waiting for the Cap to come back) ends.
            self.run(["systemctl", "stop", "--no-block", CAPSEAT_UNIT])
        self._unit("start" if on else "stop", NODE_UNIT)
        return {}

    def node_boot(self, value: object) -> Dict[str, Any]:
        self._unit("enable" if validate.boolean(value) else "disable", NODE_UNIT)
        return {}

    def node_restart(self) -> Dict[str, Any]:
        self._unit("restart", NODE_UNIT)
        return {}

    def _apply_node_setting(self) -> None:
        # The node reads its settings at start; a stopped node picks them up when it starts.
        self.run(["systemctl", "try-restart", NODE_UNIT])

    def bluetooth(self, value: object) -> Dict[str, Any]:
        confile.set_key(self.paths.node_conf, "ble", "true" if validate.boolean(value) else "false")
        self._apply_node_setting()
        return {}

    def pairing_method(self, value: object) -> Dict[str, Any]:
        if value not in PAIRING_METHODS:
            raise validate.Invalid("the pairing method is passkey or justworks")
        confile.set_key(self.paths.node_conf, "ble_pairing", str(value))
        self._apply_node_setting()
        return {}

    def cap_policy(self, value: object) -> Dict[str, Any]:
        st = appsettings.load(self.paths)
        st["cap_removed"] = validate.cap_policy(value)
        appsettings.save(self.paths, st)
        return {}

    # -- the node's own settings (companion protocol, through the app's listener) -----------

    def _conn(self) -> companion.Conn:
        host, port = proxycfg.tool_endpoint(self.paths)
        if not port:
            raise ActionError("the app's proxy listener is missing (see the package's postinst)")
        try:
            return companion.Conn(host, port, timeout=8.0)
        except companion.NodeError as exc:
            raise ActionError(str(exc)) from None

    def _node(self, fn: Callable[[companion.Conn], Any]) -> Any:
        try:
            with self._conn() as c:
                return fn(c)
        except companion.NodeError as exc:
            raise ActionError(str(exc)) from None

    def node_set_name(self, name: object) -> Dict[str, Any]:
        n = validate.node_name(name)
        self._node(lambda c: companion.set_name(c, n))
        return {}

    def node_set_radio(self, freq: object, bw: object, sf: object, cr: object) -> Dict[str, Any]:
        f, b = validate.frequency_khz(freq), validate.bandwidth_hz(bw)
        s, r = validate.spreading_factor(sf), validate.coding_rate(cr)

        def go(c: companion.Conn) -> None:
            repeat = companion.device_query(c).get("repeat", False)  # keep the client-repeat setting
            companion.set_radio(c, f, b, s, r, repeat)
        # The node applies new radio settings at once (radio_driver.setParams); no restart.
        self._node(go)
        return {}

    def node_set_tx_power(self, dbm: object) -> Dict[str, Any]:
        def go(c: companion.Conn) -> None:
            maximum = companion.app_start(c).get("max_tx_power", 22)
            companion.set_tx_power(c, validate.tx_power(dbm, maximum))
        self._node(go)
        return {}

    def node_position(self) -> Dict[str, Any]:
        """The node's own position, for the position page alone (never logged or stored)."""
        info = self._node(lambda c: companion.app_start(c, with_position=True))
        return {"set": info["position_set"], "lat": info["lat"], "lon": info["lon"]}

    def node_set_position(self, lat: object, lon: object) -> Dict[str, Any]:
        la, lo = validate.latitude(lat), validate.longitude(lon)
        self._node(lambda c: companion.set_position(c, la, lo))
        return {}

    def node_send_advert(self, flood: object) -> Dict[str, Any]:
        fl = validate.boolean(flood)
        self._node(lambda c: companion.send_advert(c, fl))
        return {}

    # -- pairing ---------------------------------------------------------------

    def _pair_file(self) -> Path:
        return self.paths.run_dir / "pair.json"

    def _set_adapter(self, prop: str, typ: str, value: str) -> None:
        rc, out = self.run(["busctl", "set-property", BLUEZ, ADAPTER_PATH,
                            "org.bluez.Adapter1", prop, typ, value])
        if rc != 0:
            raise ActionError(f"Bluetooth: {out[:120]}")

    def pair_open(self) -> Dict[str, Any]:
        self._set_adapter("PairableTimeout", "u", str(PAIR_SECONDS))
        self._set_adapter("Pairable", "b", "true")
        ends = self.now() + PAIR_SECONDS
        write_atomic(self._pair_file(), json.dumps({"opened": self.now(), "ends": ends}))
        return {"seconds": PAIR_SECONDS}

    def pair_close(self) -> Dict[str, Any]:
        self._set_adapter("Pairable", "b", "false")
        try:
            self._pair_file().unlink()
        except FileNotFoundError:
            pass
        return {}

    def pair_status(self) -> Dict[str, Any]:
        """Whether the window is open, seconds left, and (in code mode) the six-digit code."""
        rc, out = self.run(["busctl", "get-property", BLUEZ, ADAPTER_PATH,
                            "org.bluez.Adapter1", "Pairable"])
        pairable = rc == 0 and out.strip().endswith("true")
        try:
            window = json.loads(self._pair_file().read_text())
        except (FileNotFoundError, ValueError):
            window = {}
        left = max(0, int(window.get("ends", 0) - self.now())) if window else 0
        if pairable and window and left == 0:
            pairable = False
        res: Dict[str, Any] = {"open": pairable, "seconds": left if pairable else 0, "code": None}
        if pairable and window:
            rc, log = self.run(["journalctl", "-u", NODE_UNIT, "-o", "cat", "--no-pager",
                                "-n", "100", "--since", f"@{int(window['opened'])}"])
            codes = _PASSKEY.findall(log) if rc == 0 else []
            res["code"] = codes[-1] if codes else None
        return res

    # -- network: ports, reach, allowed lists, metrics port ---------------------------------

    def interfaces(self) -> Dict[str, Any]:
        """The device's network interfaces (not lo), each with its state and, when known, the
        network it joined (NetworkManager's connection name)."""
        names = []
        try:
            names = sorted(p.name for p in self.paths.sys_net.iterdir() if p.name != "lo")
        except OSError:
            pass
        nm: Dict[str, Tuple[str, str]] = {}
        rc, out = self.run(["nmcli", "-t", "-f", "DEVICE,STATE,CONNECTION", "device"])
        if rc == 0:
            for line in out.splitlines():
                parts = [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]
                if len(parts) >= 3:
                    nm[parts[0]] = (parts[1], parts[2])
        res = []
        for n in names:
            try:
                validate.ifname(n)
            except validate.Invalid:
                continue
            try:
                oper = (self.paths.sys_net / n / "operstate").read_text().strip()
            except OSError:
                oper = "unknown"
            state, conn = nm.get(n, ("", ""))
            res.append({"name": n, "up": oper == "up", "state": state or oper,
                        "network": conn if state.startswith("connected") else ""})
        return {"interfaces": res}

    def ports(self) -> Dict[str, Any]:
        return {"ports": proxycfg.ports(self.paths), "metrics": proxycfg.metrics(self.paths)}

    def _apply_ports(self) -> None:
        # The firewall first (a port that is opening is admitted only where its reach says; one
        # that is closing is already refused), then the proxy takes the new bind addresses.
        self.nft_apply()
        self.run(["systemctl", "try-restart", PROXY_UNIT])

    def port_add(self, port: object, role: object = "observer") -> Dict[str, Any]:
        name = proxycfg.add(self.paths, port, role)
        self._apply_ports()
        return {"name": name}

    def port_update(self, name: object, port: object = None, role: object = None) -> Dict[str, Any]:
        proxycfg.update(self.paths, name, port, role)
        self._apply_ports()
        return {}

    def port_remove(self, name: object) -> Dict[str, Any]:
        proxycfg.remove(self.paths, name)
        self._apply_ports()
        return {}

    def port_reach(self, name: object, interfaces: object) -> Dict[str, Any]:
        proxycfg.set_reach(self.paths, name, interfaces)
        self._apply_ports()
        return {}

    def allowed_set(self, name: object, addresses: object) -> Dict[str, Any]:
        proxycfg.set_allowed(self.paths, name, addresses)
        self.nft_apply()  # no proxy restart: the rules are in the firewall, not the proxy
        return {}

    def metrics_port(self, port: object) -> Dict[str, Any]:
        proxycfg.set_metrics_port(self.paths, port)
        self._apply_ports()
        return {}

    def metrics_reach(self, interfaces: object) -> Dict[str, Any]:
        proxycfg.set_metrics_reach(self.paths, interfaces)
        self._apply_ports()
        return {}

    def metrics_allowed(self, addresses: object) -> Dict[str, Any]:
        proxycfg.set_metrics_allowed(self.paths, addresses)
        self.nft_apply()
        return {}

    def nft_apply(self) -> Dict[str, Any]:
        script = nft.ruleset(proxycfg.guarded_ports(self.paths))
        rc, out = self.run(["nft", "-f", "-"], stdin=script)
        if rc != 0:
            raise ActionError(f"nft: {out[:160]}")
        return {}

    def nft_remove(self) -> None:
        """Drop the table (used by the package's prerm through the helper's command line)."""
        self.run(["nft", "-f", "-"], stdin=nft.ruleset([]))

    # -- statistics --------------------------------------------------------------

    def stats_record(self, value: object) -> Dict[str, Any]:
        on = validate.boolean(value)
        st = appsettings.load(self.paths)
        st["record"] = on
        appsettings.save(self.paths, st)
        self._unit("enable" if on else "disable", "--now", SAMPLER_UNIT)
        return {}

    def stats_keep(self, days: object) -> Dict[str, Any]:
        st = appsettings.load(self.paths)
        st["keep_days"] = validate.keep_days(days)
        appsettings.save(self.paths, st)
        return {}

    def _rates(self, stats: Dict[str, Any]) -> Dict[str, float]:
        t = self.now()
        cur = {k: int(stats[k]) for k in ("recv", "sent", "recv_errors") if k in stats}
        if len(cur) < 3:
            return {}
        self._hist = [(ht, h) for ht, h in self._hist if t - ht <= RATE_WINDOW_S
                      and all(h[k] <= cur[k] for k in cur)]  # a node restart starts over
        self._hist.append((t, cur))
        t0, h0 = self._hist[0]
        if t - t0 < 10:
            return {}
        return {k: round((cur[k] - h0[k]) * 60.0 / (t - t0), 2) for k in cur}

    def stats_live(self, contacts: object = False) -> Dict[str, Any]:
        """Everything the Status and stats pages show, now. Positions are never part of it."""
        with_contacts = validate.boolean(contacts)
        out = collect.node(self.paths, with_contacts)
        names: Dict[str, str] = {}
        if "contacts" in out:
            names = {c["public_key"]: c["name"] for c in out["contacts"]}
            out["contact_counts"] = collect.contact_counts(out.pop("contacts"))
        out["rates"] = self._rates(out.get("stats", {}))
        out["proxy"] = collect.proxy(self.paths)
        out["heard"] = collect.heard(self.paths, names, now=self.now())
        out["units"] = collect.units(self.run)
        nu = collect.node_unit(self.run)
        out["node_unit"] = {k: nu[k] for k in ("restarts", "active", "result", "exit_status")}
        pr = collect.process(nu["pid"])
        if pr:
            out["rss_kb"] = pr["rss_kb"]
            t = self.now()
            prev = self._proc
            if prev and prev["pid"] == nu["pid"] and t - prev["t"] >= 1:
                out["cpu"] = round(100.0 * (pr["cpu_ticks"] - prev["ticks"]) / pr["hz"] / (t - prev["t"]), 1)
            self._proc = {"pid": nu["pid"], "ticks": pr["cpu_ticks"], "t": t}
        out["battery"] = collect.battery(self.paths)
        out["cap"] = collect.cap(self.paths)
        out["bluetooth"] = collect.bluetooth(self.run)
        ports = proxycfg.ports(self.paths)
        peers = collect.peers(self.run, [p["port"] for p in ports])
        sess = out["proxy"].get("sessions", {})
        unread = out["proxy"].get("unread", {})
        out["ports"] = [{"name": p["name"], "port": p["port"], "reach": p["reach"],
                         "clients": sess.get(p["name"], len(peers.get(p["port"], []))),
                         "unread": unread.get(p["cursor_group"]), "peers": peers.get(p["port"], [])}
                        for p in ports]
        return out
