"""Input checks for everything that reaches a file or a command."""

import ipaddress
import re
from typing import List, Union

from .config import PORT_MAX, PORT_MIN, RESERVED_PORTS, ROLES

NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


class Invalid(ValueError):
    """A request the helper refuses."""


def port(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise Invalid("the port must be a number")
    if not PORT_MIN <= value <= PORT_MAX:
        raise Invalid(f"the port must be {PORT_MIN} to {PORT_MAX}")
    if value in RESERVED_PORTS:
        raise Invalid(f"port {value} is used by the node or the metrics")
    return value


def role(value: object) -> str:
    if value not in ROLES:
        raise Invalid("the permission must be one of " + ", ".join(ROLES))
    return value  # type: ignore[return-value]


def name(value: object) -> str:
    if not isinstance(value, str) or not NAME.match(value):
        raise Invalid("not a valid access port name")
    return value


def boolean(value: object) -> bool:
    if not isinstance(value, bool):
        raise Invalid("expected true or false")
    return value


def address(value: object) -> str:
    """An IPv4 or IPv6 address or network (CIDR), in its canonical text form."""
    if not isinstance(value, str) or len(value) > 64:
        raise Invalid("not an address")
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        raise Invalid(f"not an address: {value[:40]!r}") from None
    if net.prefixlen == 0:
        raise Invalid("0.0.0.0/0 allows everyone: leave the list empty instead")
    return str(net)


def addresses(values: object) -> List[str]:
    if not isinstance(values, list) or len(values) > 32:
        raise Invalid("the list must have at most 32 addresses")
    out: List[str] = []
    for v in values:
        a = address(v)
        if a not in out:
            out.append(a)
    return out


def bind_parts(bind: str) -> "tuple[str, int]":
    host, _, p = bind.rpartition(":")
    return host.strip("[]"), int(p)


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"
