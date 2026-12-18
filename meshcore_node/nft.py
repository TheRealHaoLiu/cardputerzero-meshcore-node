"""The app's own nftables table: per access port, accept the listed addresses, reject the rest.

A port with an empty list gets no rule (anyone who can reach it connects). A port bound to
loopback gets no rule either (nothing outside can reach it, and a rule would shut out the
device's own clients). The ruleset is generated from validated numbers and parsed addresses
only, and loaded with ``nft -f -`` as one transaction (the table is replaced, never edited).
"""

import ipaddress
from typing import Any, Dict, List

from .config import NFT_TABLE


def ruleset(ports: List[Dict[str, Any]]) -> str:
    """The nft script that makes the table match ``ports`` (the output of proxycfg.ports)."""
    out = [f"add table inet {NFT_TABLE}", f"delete table inet {NFT_TABLE}"]
    rules = []
    for p in ports:
        if p["local_only"] or not p["allowed"]:
            continue
        port = int(p["port"])
        v4 = [str(ipaddress.ip_network(a)) for a in p["allowed"] if ipaddress.ip_network(a).version == 4]
        v6 = [str(ipaddress.ip_network(a)) for a in p["allowed"] if ipaddress.ip_network(a).version == 6]
        if v4:
            rules.append(f"    tcp dport {port} ip saddr {{ {', '.join(v4)} }} accept")
        if v6:
            rules.append(f"    tcp dport {port} ip6 saddr {{ {', '.join(v6)} }} accept")
        rules.append(f"    tcp dport {port} reject with tcp reset")
    if rules:
        out += [f"table inet {NFT_TABLE} {{", "  chain input {",
                "    type filter hook input priority 0; policy accept;", *rules, "  }", "}"]
    return "\n".join(out) + "\n"
