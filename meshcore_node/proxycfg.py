"""The proxy's ports (its `listeners`) and metrics port, with each one's reach and allowed list.

The proxy's own file is `/etc/meshcore-proxy/config.yaml`; this module changes only the
`listeners` list and `metrics.bind` in it (the proxy refuses unknown keys, so reach and allowed
live in the app's settings, appsettings.py). A change rewrites the file in YAML's own layout,
which drops its comments.

A port has a number, permissions (the proxy's role), reach (interfaces; empty means this device
only) and allowed (addresses, network traffic only). Reach empty: the proxy binds 127.0.0.1.
Reach set: it binds 0.0.0.0 and the firewall table admits the port from `lo` and the listed
interfaces only (nft.py).

The app's own listener (TOOL_LISTENER, 127.0.0.1:5991) is hidden: it is not in :func:`ports`
and cannot be changed or removed here.
"""

from pathlib import Path
from typing import Any, Dict, List

import yaml

from . import appsettings, validate
from .atomic import write_atomic
from .config import DEFAULT_METRICS_PORT, NODE_PORT, TOOL_LISTENER, TOOL_PORT, Paths

SAFE_ADMIN = {"allow_private_key_export": False, "allow_factory_reset": False}


def load(path: Path) -> Dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except FileNotFoundError:
        raise validate.Invalid("the proxy has no settings file yet") from None
    except yaml.YAMLError:
        raise validate.Invalid("the proxy settings file is not valid YAML") from None
    if not isinstance(data, dict):
        raise validate.Invalid("the proxy settings file is not a mapping")
    if not isinstance(data.get("listeners"), list):
        data["listeners"] = []
    return data


def save(path: Path, data: Dict[str, Any]) -> None:
    text = ("# Rewritten by cardputerzero-meshcore-node (ports and metrics port); other keys are kept.\n"
            "# A port bound to 0.0.0.0 is narrowed by the app's nftables table to the chosen\n"
            "# interfaces (cardputerzero-meshcore-nft.service).\n"
            + yaml.safe_dump(data, sort_keys=False, default_flow_style=False))
    write_atomic(path, text)


def _host_for(reach: List[str]) -> str:
    return "0.0.0.0" if reach else "127.0.0.1"


def _user_listeners(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [ln for ln in data["listeners"] if isinstance(ln, dict) and ln.get("name") != TOOL_LISTENER]


def _metrics_bind(data: Dict[str, Any]) -> "tuple[str, int]":
    m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    if not m.get("bind") or m.get("disabled"):
        return "", 0
    return validate.bind_parts(str(m["bind"]))


def ports(paths: Paths) -> List[Dict[str, Any]]:
    data, st = load(paths.proxy_conf), appsettings.load(paths)
    out = []
    for ln in _user_listeners(data):
        host, p = validate.bind_parts(str(ln.get("bind", ":0")))
        acc = appsettings.access(st, str(ln.get("name")))
        out.append({"name": ln.get("name"), "role": ln.get("role", "chat"), "port": p, "host": host,
                    "reach": acc["reach"], "allowed": acc["allowed"],
                    "cursor_group": ln.get("cursor_group") or ln.get("name"),
                    "local_only": validate.is_loopback(host)})
    return out


def metrics(paths: Paths) -> Dict[str, Any]:
    data, st = load(paths.proxy_conf), appsettings.load(paths)
    host, p = _metrics_bind(data)
    return {"port": p, "host": host, "enabled": bool(p), "reach": st["metrics"]["reach"],
            "allowed": st["metrics"]["allowed"], "local_only": validate.is_loopback(host) if p else True}


def guarded_ports(paths: Paths) -> List[Dict[str, Any]]:
    """Every TCP port of the node, the proxy and the app, with its reach and allowed list: the
    input of the firewall table. Reserved ports and ports with no reach are loopback only."""
    data, st = load(paths.proxy_conf), appsettings.load(paths)
    out = [{"port": NODE_PORT, "reach": [], "allowed": []}]
    for ln in data["listeners"]:
        if not isinstance(ln, dict):
            continue
        _, p = validate.bind_parts(str(ln.get("bind", ":0")))
        if not p:
            continue
        acc = appsettings.access(st, str(ln.get("name"))) if ln.get("name") != TOOL_LISTENER \
            else {"reach": [], "allowed": []}
        out.append({"port": p, "reach": acc["reach"], "allowed": acc["allowed"]})
    _, mp = _metrics_bind(data)
    if mp:
        out.append({"port": mp, "reach": st["metrics"]["reach"], "allowed": st["metrics"]["allowed"]})
    seen, uniq = set(), []
    for p in out:
        if p["port"] not in seen:
            seen.add(p["port"])
            uniq.append(p)
    return uniq


def _find(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    for ln in _user_listeners(data):
        if ln.get("name") == name:
            return ln
    raise validate.Invalid("no such port")


def _check_free(data: Dict[str, Any], port: int, ignore: str = "", metrics_too: bool = True) -> None:
    for ln in data["listeners"]:
        if isinstance(ln, dict) and ln.get("name") != ignore \
                and validate.bind_parts(str(ln.get("bind", ":0")))[1] == port:
            raise validate.Invalid(f"port {port} is already in use")
    if metrics_too and _metrics_bind(data)[1] == port:
        raise validate.Invalid(f"port {port} is the metrics port")


def add(paths: Paths, port: object, role: object = "observer") -> str:
    p, r = validate.port(port), validate.role(role)
    data = load(paths.proxy_conf)
    _check_free(data, p)
    names = {ln.get("name") for ln in data["listeners"] if isinstance(ln, dict)}
    n = 1
    while f"access-{n}" in names:
        n += 1
    name = f"access-{n}"
    ln: Dict[str, Any] = {"name": name, "role": r, "bind": f"127.0.0.1:{p}", "cursor_group": name}
    if r == "admin":
        ln.update(SAFE_ADMIN)
    data["listeners"].append(ln)
    save(paths.proxy_conf, data)
    return name


def update(paths: Paths, name: object, port: object = None, role: object = None) -> None:
    n = validate.name(name)
    data = load(paths.proxy_conf)
    ln = _find(data, n)
    if port is not None:
        p = validate.port(port)
        _check_free(data, p, ignore=n)
        host, _ = validate.bind_parts(str(ln["bind"]))
        ln["bind"] = f"{host}:{p}" if ":" not in host else f"[{host}]:{p}"
    if role is not None:
        ln["role"] = validate.role(role)
        if ln["role"] == "admin":
            for k, v in SAFE_ADMIN.items():
                ln.setdefault(k, v)  # never switch the two dangerous flags on
    save(paths.proxy_conf, data)


def remove(paths: Paths, name: object) -> None:
    n = validate.name(name)
    data = load(paths.proxy_conf)
    _find(data, n)
    data["listeners"] = [ln for ln in data["listeners"] if not (isinstance(ln, dict) and ln.get("name") == n)]
    save(paths.proxy_conf, data)
    st = appsettings.load(paths)
    if st["ports"].pop(n, None) is not None:
        appsettings.save(paths, st)


def set_reach(paths: Paths, name: object, interfaces: object) -> None:
    n = validate.name(name)
    reach = validate.ifnames(interfaces)
    data = load(paths.proxy_conf)
    ln = _find(data, n)
    _, p = validate.bind_parts(str(ln["bind"]))
    ln["bind"] = f"{_host_for(reach)}:{p}"
    st = appsettings.load(paths)
    acc = appsettings.access(st, n)
    st["ports"][n] = {"reach": reach, "allowed": acc["allowed"]}
    appsettings.save(paths, st)  # the firewall's input first, then the proxy's bind
    save(paths.proxy_conf, data)


def set_allowed(paths: Paths, name: object, addresses: object) -> None:
    n = validate.name(name)
    _find(load(paths.proxy_conf), n)
    addrs = validate.addresses(addresses)
    st = appsettings.load(paths)
    acc = appsettings.access(st, n)
    st["ports"][n] = {"reach": acc["reach"], "allowed": addrs}
    appsettings.save(paths, st)


def set_metrics_port(paths: Paths, port: object) -> None:
    p = validate.port(port)
    data = load(paths.proxy_conf)
    _check_free(data, p, metrics_too=False)
    st = appsettings.load(paths)
    m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    m["bind"] = f"{_host_for(st['metrics']['reach'])}:{p}"
    data["metrics"] = m
    save(paths.proxy_conf, data)


def set_metrics_reach(paths: Paths, interfaces: object) -> None:
    reach = validate.ifnames(interfaces)
    data = load(paths.proxy_conf)
    _, p = _metrics_bind(data)
    m = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    m["bind"] = f"{_host_for(reach)}:{p or DEFAULT_METRICS_PORT}"
    m.pop("disabled", None)
    data["metrics"] = m
    st = appsettings.load(paths)
    st["metrics"] = {"reach": reach, "allowed": st["metrics"]["allowed"]}
    appsettings.save(paths, st)
    save(paths.proxy_conf, data)


def set_metrics_allowed(paths: Paths, addresses: object) -> None:
    addrs = validate.addresses(addresses)
    st = appsettings.load(paths)
    st["metrics"] = {"reach": st["metrics"]["reach"], "allowed": addrs}
    appsettings.save(paths, st)


def tool_endpoint(paths: Paths) -> "tuple[str, int]":
    """Where the helper and the sampler reach the node: the app's own listener if it is there,
    else (before the migration ran) nothing."""
    try:
        data = load(paths.proxy_conf)
    except validate.Invalid:
        return "", 0
    for ln in data["listeners"]:
        if isinstance(ln, dict) and ln.get("name") == TOOL_LISTENER:
            host, p = validate.bind_parts(str(ln.get("bind", ":0")))
            return (host if validate.is_loopback(host) else "127.0.0.1"), p
    return "", 0


def metrics_url(paths: Paths) -> str:
    try:
        host, p = _metrics_bind(load(paths.proxy_conf))
    except validate.Invalid:
        return ""
    if not p:
        return ""
    return f"http://127.0.0.1:{p}/metrics"


TOOL_LISTENER_ENTRY = {"name": TOOL_LISTENER, "role": "admin", "bind": f"127.0.0.1:{TOOL_PORT}",
                       "cursor_group": TOOL_LISTENER, "replay_rx_log_on_sync": False, **SAFE_ADMIN}
