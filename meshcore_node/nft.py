"""The app's own nftables table: every TCP port of the node, the proxy and the app is admitted
from `lo` and from the interfaces in its reach, narrowed by its allowed list, and rejected from
everywhere else (IPv4 and IPv6: the table is `inet`).

    port with no reach       lo accept; reject                (this device only)
    reach wlan0, no list     lo accept; wlan0 accept; reject
    reach wlan0, a list      lo accept; wlan0 + listed sources accept; reject

Interfaces are matched by name (`iifname`), so an interface that is down or absent is valid and
the rule applies when it appears. The ruleset is generated from validated numbers, interface
names and parsed addresses only, and loaded with ``nft -f -`` as one transaction (the table is
replaced, never edited).
"""

import ipaddress
from typing import Any, Dict, List

from . import validate
from .config import NFT_TABLE


def _set(items: List[str], quote: bool = False) -> str:
    vals = [f'"{i}"' if quote else i for i in items]
    return vals[0] if len(vals) == 1 else "{ " + ", ".join(vals) + " }"


def rules_for(p: Dict[str, Any]) -> List[str]:
    port = p["port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise validate.Invalid("not a port")
    out = [f'    iifname "lo" tcp dport {port} accept']
    reach = validate.ifnames(list(p.get("reach") or []))
    if reach:
        ifs = _set(reach, quote=True)
        nets = [ipaddress.ip_network(a) for a in validate.addresses(list(p.get("allowed") or []))]
        v4 = [str(n) for n in nets if n.version == 4]
        v6 = [str(n) for n in nets if n.version == 6]
        if not nets:
            out.append(f"    iifname {ifs} tcp dport {port} accept")
        if v4:
            out.append(f"    iifname {ifs} ip saddr {_set(v4)} tcp dport {port} accept")
        if v6:
            out.append(f"    iifname {ifs} ip6 saddr {_set(v6)} tcp dport {port} accept")
    out.append(f"    tcp dport {port} reject with tcp reset")
    return out


def ruleset(ports: List[Dict[str, Any]]) -> str:
    """The nft script that makes the table match ``ports`` (proxycfg.guarded_ports). An empty
    list drops the table."""
    out = [f"add table inet {NFT_TABLE}", f"delete table inet {NFT_TABLE}"]
    rules: List[str] = []
    for p in ports:
        rules += rules_for(p)
    if rules:
        out += [f"table inet {NFT_TABLE} {{", "  chain input {",
                "    type filter hook input priority 0; policy accept;", *rules, "  }", "}"]
    return "\n".join(out) + "\n"
