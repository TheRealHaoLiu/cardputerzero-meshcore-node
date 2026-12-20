"""Input checks for everything that reaches a file, a command or the node."""

import ipaddress
import math
import re
from typing import List

from .config import (CAP_POLICIES, KEEP_DAYS, NODE_PORT, PORT_MAX, PORT_MIN, ROLES, TOOL_PORT)

NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
# A network interface name as the kernel allows it (IFNAMSIZ 16 with the NUL), limited to the
# characters that are safe inside an nftables string.
IFNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$")

# The node's limits (examples/companion_radio/MyMesh.cpp at 90db8cab, CMD_SET_RADIO_PARAMS and
# CMD_SET_RADIO_TX_POWER; variants/linux/platformio.ini MAX_LORA_TX_POWER=22; node_name[32]).
FREQ_MIN_MHZ, FREQ_MAX_MHZ = 150.0, 2500.0
BANDWIDTHS_KHZ = (7.8, 10.4, 15.6, 20.8, 31.25, 41.7, 62.5, 125.0, 250.0, 500.0)  # the SX1262's own
SF_RANGE = range(5, 13)
CR_RANGE = range(5, 9)
TX_POWER_MIN = -9
NODE_NAME_MAX_BYTES = 31


class Invalid(ValueError):
    """A request the helper refuses."""


def port(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise Invalid("the port must be a number")
    if not PORT_MIN <= value <= PORT_MAX:
        raise Invalid(f"the port must be {PORT_MIN} to {PORT_MAX}")
    if value in (NODE_PORT, TOOL_PORT):
        raise Invalid(f"port {value} is kept for the node and this app")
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


def ifname(value: object) -> str:
    if not isinstance(value, str) or not IFNAME.match(value) or value == "lo":
        raise Invalid("not a network interface name")
    return value


def ifnames(values: object) -> List[str]:
    """Reach: interface names (empty = this device only). An interface that is down or absent
    is still valid: the rules match it by name when it appears."""
    if not isinstance(values, list) or len(values) > 8:
        raise Invalid("at most 8 interfaces")
    out: List[str] = []
    for v in values:
        n = ifname(v)
        if n not in out:
            out.append(n)
    return sorted(out)


def keep_days(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in KEEP_DAYS:
        raise Invalid("keep for 1, 7, 30 or 90 days")
    return value  # type: ignore[return-value]


def cap_policy(value: object) -> str:
    if value not in CAP_POLICIES:
        raise Invalid("when the Cap is removed: restore, stop or keep")
    return value  # type: ignore[return-value]


# -- the node's own settings ---------------------------------------------------------------

def node_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Invalid("the name must not be empty")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise Invalid("the name has a control character")
    if len(value.encode("utf-8")) > NODE_NAME_MAX_BYTES:
        raise Invalid(f"the name is longer than {NODE_NAME_MAX_BYTES} bytes")
    return value


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Invalid(f"{what} must be a number")
    return float(value)


def frequency_khz(mhz: object) -> int:
    f = _number(mhz, "the frequency")
    if not FREQ_MIN_MHZ <= f <= FREQ_MAX_MHZ:
        raise Invalid(f"the frequency must be {FREQ_MIN_MHZ:g} to {FREQ_MAX_MHZ:g} MHz")
    return int(round(f * 1000))


def bandwidth_hz(khz: object) -> int:
    b = _number(khz, "the bandwidth")
    for ok in BANDWIDTHS_KHZ:
        if abs(b - ok) < 0.01:
            return int(round(ok * 1000))
    raise Invalid("the bandwidth must be one of " + ", ".join(f"{b:g}" for b in BANDWIDTHS_KHZ))


def spreading_factor(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in SF_RANGE:
        raise Invalid("the spreading factor must be 5 to 12")
    return value


def coding_rate(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in CR_RANGE:
        raise Invalid("the coding rate must be 5 to 8")
    return value


def tx_power(value: object, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not TX_POWER_MIN <= value <= maximum:
        raise Invalid(f"the TX power must be {TX_POWER_MIN} to {maximum} dBm")
    return value


def latitude(value: object) -> int:
    v = _number(value, "the latitude")
    if not -90.0 <= v <= 90.0:
        raise Invalid("the latitude must be -90 to 90")
    return int(round(v * 1e6))


def longitude(value: object) -> int:
    v = _number(value, "the longitude")
    if not -180.0 <= v <= 180.0:
        raise Invalid("the longitude must be -180 to 180")
    return int(round(v * 1e6))


# -- bind addresses ------------------------------------------------------------------------

def bind_parts(bind: str) -> "tuple[str, int]":
    host, _, p = bind.rpartition(":")
    try:
        return host.strip("[]"), int(p)
    except ValueError:
        return host.strip("[]"), 0


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"
