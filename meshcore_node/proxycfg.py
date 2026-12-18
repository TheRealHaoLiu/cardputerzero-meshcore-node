"""The proxy's access ports (its `listeners`) and each port's allowed-address list.

The proxy's own file is `/etc/meshcore-proxy/config.yaml`; this module changes only the
`listeners` list in it. The first change rewrites the file in YAML's own layout, which
drops the comments of the file that postinst wrote. The allow-lists are the app's own
(`allowed.json` in the state directory) because the proxy has no setting for them: the
firewall rules (nft.py) enforce them.
"""

import json
from pathlib import Path
from typing import Any, Dict, List

import yaml

from . import validate
from .atomic import write_atomic
from .config import Paths

DEFAULT_LISTENER = {"allow_private_key_export": False, "allow_factory_reset": False}


def _load(paths: Paths) -> Dict[str, Any]:
    try:
        data = yaml.safe_load(paths.proxy_conf.read_text()) or {}
    except FileNotFoundError:
        raise validate.Invalid("the proxy has no settings file yet") from None
    if not isinstance(data, dict):
        raise validate.Invalid("the proxy settings file is not a mapping")
    data.setdefault("listeners", [])
    return data


def _save(paths: Paths, data: Dict[str, Any]) -> None:
    text = ("# Rewritten by cardputerzero-meshcore-node (the access ports); other keys are kept.\n"
            "# Listeners stay on loopback unless an administrator edits the bind address.\n"
            + yaml.safe_dump(data, sort_keys=False, default_flow_style=False))
    write_atomic(paths.proxy_conf, text)


def _allowed(paths: Paths) -> Dict[str, List[str]]:
    try:
        raw = json.loads((paths.state_dir / "allowed.json").read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, list)} if isinstance(raw, dict) else {}


def _save_allowed(paths: Paths, allowed: Dict[str, List[str]]) -> None:
    write_atomic(paths.state_dir / "allowed.json", json.dumps(allowed, indent=2, sort_keys=True) + "\n")


def ports(paths: Paths) -> List[Dict[str, Any]]:
    data, allowed = _load(paths), _allowed(paths)
    out = []
    for ln in data["listeners"]:
        host, p = validate.bind_parts(str(ln.get("bind", ":0")))
        out.append({"name": ln.get("name"), "role": ln.get("role"), "port": p, "host": host,
                    "local_only": validate.is_loopback(host),
                    "allowed": allowed.get(ln.get("name"), [])})
    return out


def _find(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    for ln in data["listeners"]:
        if ln.get("name") == name:
            return ln
    raise validate.Invalid("no such access port")


def _check_free(data: Dict[str, Any], port: int, ignore: str = "") -> None:
    for ln in data["listeners"]:
        if ln.get("name") != ignore and validate.bind_parts(str(ln.get("bind", ":0")))[1] == port:
            raise validate.Invalid(f"port {port} is already an access port")


def add(paths: Paths, port: object, role: object = "observer") -> str:
    p, r = validate.port(port), validate.role(role)
    data = _load(paths)
    _check_free(data, p)
    names = {ln.get("name") for ln in data["listeners"]}
    n = 1
    while f"access-{n}" in names:
        n += 1
    name = f"access-{n}"
    ln: Dict[str, Any] = {"name": name, "role": r, "bind": f"127.0.0.1:{p}", "cursor_group": name}
    if r == "admin":
        ln.update(DEFAULT_LISTENER)
    data["listeners"].append(ln)
    _save(paths, data)
    return name


def update(paths: Paths, name: object, port: object = None, role: object = None) -> None:
    n = validate.name(name)
    data = _load(paths)
    ln = _find(data, n)
    if port is not None:
        p = validate.port(port)
        _check_free(data, p, ignore=n)
        host, _ = validate.bind_parts(str(ln["bind"]))
        ln["bind"] = f"{host}:{p}" if ":" not in host else f"[{host}]:{p}"
    if role is not None:
        ln["role"] = validate.role(role)
        if ln["role"] == "admin":
            for k, v in DEFAULT_LISTENER.items():
                ln.setdefault(k, v)  # never switch the two dangerous flags on
    _save(paths, data)


def remove(paths: Paths, name: object) -> None:
    n = validate.name(name)
    data = _load(paths)
    _find(data, n)
    data["listeners"] = [ln for ln in data["listeners"] if ln.get("name") != n]
    _save(paths, data)
    allowed = _allowed(paths)
    if allowed.pop(n, None) is not None:
        _save_allowed(paths, allowed)


def set_allowed(paths: Paths, name: object, addresses: object) -> None:
    n = validate.name(name)
    _find(_load(paths), n)
    addrs = validate.addresses(addresses)
    allowed = _allowed(paths)
    if addrs:
        allowed[n] = addrs
    else:
        allowed.pop(n, None)
    _save_allowed(paths, allowed)
