"""The helper's actions. Each one is a fixed function; :data:`ACTIONS` is the whole list of
what a client can ask for, and :meth:`Actions.call` refuses anything else."""

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import companion, confile, nft, proxycfg, validate
from .atomic import write_atomic
from .config import (ADAPTER, NODE_UNIT, PAIR_SECONDS, PAIRING_METHODS, PROXY_UNIT,
                     Paths)
from .system import Runner

_PASSKEY = re.compile(r"BLE: pairing code (\d{6})")
BLUEZ = "org.bluez"
ADAPTER_PATH = f"/org/bluez/{ADAPTER}"


class ActionError(RuntimeError):
    pass


class Actions:
    def __init__(self, paths: Optional[Paths] = None, runner: Optional[Runner] = None,
                 now: Callable[[], float] = time.time) -> None:
        self.paths = paths or Paths()
        self.run = (runner or Runner()).run
        self.now = now
        self.ACTIONS: Dict[str, Callable[..., Dict[str, Any]]] = {
            "status": self.status, "node_info": self.node_info,
            "node_running": self.node_running, "node_boot": self.node_boot,
            "node_restart": self.node_restart,
            "bluetooth": self.bluetooth, "pairing_method": self.pairing_method,
            "pair_open": self.pair_open, "pair_close": self.pair_close,
            "pair_status": self.pair_status,
            "proxy_running": self.proxy_running, "proxy_boot": self.proxy_boot,
            "ports": self.ports, "port_add": self.port_add, "port_update": self.port_update,
            "port_remove": self.port_remove, "allowed_set": self.allowed_set,
            "nft_apply": self.nft_apply,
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

    def _unit(self, verb: str, unit: str) -> str:
        rc, out = self.run(["systemctl", verb, unit])
        if rc != 0:
            raise ActionError(f"systemctl {verb} {unit} failed: {out[:120]}")
        return out

    def _is_active(self, unit: str) -> bool:
        return self.run(["systemctl", "is-active", unit])[1].strip() == "active"

    def _is_enabled(self, unit: str) -> bool:
        return self.run(["systemctl", "is-enabled", unit])[1].strip() == "enabled"

    # -- status ----------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        conf = confile.read(self.paths.node_conf)
        return {
            "node_running": self._is_active(NODE_UNIT), "node_boot": self._is_enabled(NODE_UNIT),
            "proxy_running": self._is_active(PROXY_UNIT), "proxy_boot": self._is_enabled(PROXY_UNIT),
            "bluetooth": conf.get("ble", "true").lower() != "false",
            "pairing_method": conf.get("ble_pairing", "justworks"),
        }

    def node_info(self) -> Dict[str, Any]:
        """Name and contact count through the proxy's observer port, and who is connected
        over Bluetooth (BlueZ). Slow: the tile asks for it only on the Status page."""
        info: Dict[str, Any] = {"connected": self._ble_connected()}
        try:
            obs = [p for p in proxycfg.ports(self.paths) if p["role"] == "observer" and p["local_only"]]
        except validate.Invalid:
            obs = []
        if obs and self._is_active(PROXY_UNIT):
            info.update(companion.look(obs[0]["host"], obs[0]["port"]))
        return info

    def _ble_connected(self) -> List[str]:
        rc, out = self.run(["busctl", "--json=short", "call", BLUEZ, "/",
                            "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"])
        if rc != 0:
            return []
        try:
            objs = json.loads(out)["data"][0]
        except (ValueError, KeyError, IndexError, TypeError):
            return []
        names = []
        for props in objs.values():
            dev = props.get("org.bluez.Device1")
            if dev and dev.get("Connected", {}).get("data") is True:
                names.append(str(dev.get("Alias", dev.get("Name", {})).get("data", "?")))
        return sorted(names)

    # -- node ------------------------------------------------------------------

    def node_running(self, value: object) -> Dict[str, Any]:
        self._unit("start" if validate.boolean(value) else "stop", NODE_UNIT)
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

    # -- proxy and access ports -------------------------------------------------

    def proxy_running(self, value: object) -> Dict[str, Any]:
        self._unit("start" if validate.boolean(value) else "stop", PROXY_UNIT)
        return {}

    def proxy_boot(self, value: object) -> Dict[str, Any]:
        self._unit("enable" if validate.boolean(value) else "disable", PROXY_UNIT)
        return {}

    def ports(self) -> Dict[str, Any]:
        return {"ports": proxycfg.ports(self.paths)}

    def _apply_ports(self) -> None:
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

    def allowed_set(self, name: object, addresses: object) -> Dict[str, Any]:
        proxycfg.set_allowed(self.paths, name, addresses)
        self.nft_apply()  # no proxy restart: the rules are in the firewall, not the proxy
        return {}

    def nft_apply(self) -> Dict[str, Any]:
        script = nft.ruleset(proxycfg.ports(self.paths))
        rc, out = self.run(["nft", "-f", "-"], stdin=script)
        if rc != 0:
            raise ActionError(f"nft: {out[:160]}")
        return {}

    def nft_remove(self) -> None:
        """Drop the table (used by the package's prerm through the helper's command line)."""
        self.run(["nft", "-f", "-"], stdin=nft.ruleset([]))
