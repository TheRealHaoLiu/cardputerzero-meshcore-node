"""The companion protocol, spoken to the node through the app's own proxy listener (5991).

Framing: `<` + 2-byte little-endian length + payload to the node, `>` + length + payload back.
Layouts are from examples/companion_radio/MyMesh.cpp at 90db8cab (the shipped node).

What this module asks for: CMD_DEVICE_QUERY (firmware, build date, client repeat), CMD_APP_START
(self info), CMD_GET_STATS (core, radio, packets), CMD_GET_BATT_AND_STORAGE, CMD_GET_CONTACTS
(type and name of each contact). What it changes, each only when the helper's action asks:
CMD_SET_ADVERT_NAME, CMD_SET_RADIO_PARAMS, CMD_SET_RADIO_TX_POWER, CMD_SET_ADVERT_LATLON,
CMD_SEND_SELF_ADVERT. Nothing else is ever sent (no private key export, no factory reset: the
listener refuses them too).

Positions: self info and every contact carry a latitude and longitude. :func:`parse_self_info`
keeps the node's own only as "set or not" unless asked (``with_position``, for the position page
alone); contacts' positions are never read.
"""

import socket
import struct
import time
from typing import Any, Callable, Dict, List, Optional

CMD_APP_START, CMD_GET_CONTACTS, CMD_SEND_SELF_ADVERT, CMD_SET_ADVERT_NAME = 1, 4, 7, 8
CMD_SET_RADIO_PARAMS, CMD_SET_RADIO_TX_POWER, CMD_SET_ADVERT_LATLON = 11, 12, 14
CMD_GET_BATT_AND_STORAGE, CMD_DEVICE_QUERY, CMD_GET_STATS = 20, 22, 56
RESP_OK, RESP_ERR, RESP_CONTACTS_START, RESP_CONTACT, RESP_END_OF_CONTACTS = 0, 1, 2, 3, 4
RESP_SELF_INFO, RESP_BATT_AND_STORAGE, RESP_DEVICE_INFO, RESP_DISABLED, RESP_STATS = 5, 12, 13, 15, 24
STATS_CORE, STATS_RADIO, STATS_PACKETS = 0, 1, 2
ADV_TYPES = {1: "companion", 2: "repeater", 3: "room", 4: "sensor"}
ERRORS = {1: "not supported", 2: "not found", 3: "table full", 4: "busy", 5: "storage error",
          6: "refused by the node"}
APP_NAME = b"cardputerzero-meshcore-node"
PROTOCOL_VERSION = 3


class NodeError(RuntimeError):
    """The node (or the proxy) said no, or did not answer."""


def frame(payload: bytes) -> bytes:
    return b"<" + struct.pack("<H", len(payload)) + payload


def parse(buf: bytes):
    """(complete `>` frames in ``buf``, the rest); noise before a `>` is skipped."""
    frames = []
    while True:
        i = buf.find(b">")
        if i < 0 or len(buf) < i + 3:
            return frames, buf[i:] if i >= 0 else b""
        n = struct.unpack("<H", buf[i + 1:i + 3])[0]
        if len(buf) < i + 3 + n:
            return frames, buf[i:]
        frames.append(buf[i + 3:i + 3 + n])
        buf = buf[i + 3 + n:]


class Conn:
    """One connection: send a command, wait for the reply whose first byte is in ``codes``.
    Push frames (0x80 and up) that arrive in between are skipped."""

    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.timeout = timeout
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise NodeError(f"cannot reach the node ({exc.strerror or exc})") from None
        self.buf = b""

    def close(self) -> None:
        self.sock.close()

    def __enter__(self) -> "Conn":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _frames(self, deadline: float):
        while True:
            frames, self.buf = parse(self.buf)
            for f in frames:
                yield f
            left = deadline - time.monotonic()
            if left <= 0:
                raise NodeError("the node did not answer")
            self.sock.settimeout(max(0.05, left))
            try:
                chunk = self.sock.recv(4096)
            except (socket.timeout, OSError):
                raise NodeError("the node did not answer") from None
            if not chunk:
                raise NodeError("the connection closed")
            self.buf += chunk

    def request(self, payload: bytes, codes: "tuple[int, ...]") -> bytes:
        self.sock.sendall(frame(payload))
        deadline = time.monotonic() + self.timeout
        for f in self._frames(deadline):
            if not f or f[0] >= 0x80:
                continue  # a push frame (advert, rx log, message waiting): not ours
            if f[0] == RESP_ERR and RESP_ERR not in codes:
                raise NodeError(ERRORS.get(f[1] if len(f) > 1 else 0, "the node refused it"))
            if f[0] == RESP_DISABLED:
                raise NodeError("the proxy does not allow this command on this port")
            if f[0] in codes:
                return f
        raise NodeError("the node did not answer")  # pragma: no cover

    def stream(self, payload: bytes, item: int, end: int, on_item: Callable[[bytes], None]) -> None:
        self.sock.sendall(frame(payload))
        deadline = time.monotonic() + self.timeout * 3
        started = False
        for f in self._frames(deadline):
            if not f or f[0] >= 0x80:
                continue
            if f[0] == RESP_ERR:
                raise NodeError(ERRORS.get(f[1] if len(f) > 1 else 0, "the node refused it"))
            if f[0] == RESP_CONTACTS_START:
                started = True
            elif f[0] == item and started:
                on_item(f)
            elif f[0] == end and started:
                return

    def ok(self, payload: bytes) -> None:
        self.request(payload, (RESP_OK,))


# -- replies -------------------------------------------------------------------------------

def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def parse_device_info(f: bytes) -> Dict[str, Any]:
    """RESP_DEVICE_INFO: code, version, max contacts/2, max channels, BLE PIN (4, skipped), build
    date (12), manufacturer (40), firmware version (20), client repeat, path hash mode."""
    out: Dict[str, Any] = {"protocol": f[1] if len(f) > 1 else 0}
    if len(f) >= 20:
        out["build_date"] = _cstr(f[8:20])
    if len(f) >= 60:
        out["manufacturer"] = _cstr(f[20:60])
    if len(f) >= 80:
        out["firmware"] = _cstr(f[60:80])
    out["repeat"] = bool(f[80]) if len(f) > 80 else False
    return out


def parse_self_info(f: bytes, with_position: bool = False) -> Dict[str, Any]:
    """RESP_SELF_INFO: code, type, TX power, max TX power, public key (32), lat, lon (int32 x1e6),
    multi acks, advert location policy, telemetry modes, manual add, freq (kHz), bw (Hz), sf, cr,
    name. The position is reduced to ``position_set`` unless ``with_position``."""
    if len(f) < 58:
        raise NodeError("short self info")
    lat, lon = struct.unpack_from("<ii", f, 36)
    freq, bw = struct.unpack_from("<II", f, 48)
    out: Dict[str, Any] = {
        "tx_power": struct.unpack_from("<b", f, 2)[0], "max_tx_power": struct.unpack_from("<b", f, 3)[0],
        "public_key": f[4:36].hex(), "freq_mhz": freq / 1000.0, "bw_khz": bw / 1000.0,
        "sf": f[56], "cr": f[57], "name": f[58:].decode("utf-8", "replace"),
        "position_set": bool(lat or lon),
    }
    if with_position:
        out["lat"], out["lon"] = lat / 1e6, lon / 1e6
    return out


def parse_stats(f: bytes) -> Dict[str, Any]:
    kind = f[1] if len(f) > 1 else -1
    if kind == STATS_CORE and len(f) >= 11:
        mv, up, errf, q = struct.unpack_from("<HIHB", f, 2)
        return {"battery_mv": mv, "uptime_s": up, "err_flags": errf, "queue": q}
    if kind == STATS_RADIO and len(f) >= 14:
        nf, rssi, snr4, txa, rxa = struct.unpack_from("<hbbII", f, 2)
        return {"noise_floor": nf, "last_rssi": rssi, "last_snr": snr4 / 4.0, "tx_air_s": txa,
                "rx_air_s": rxa}
    if kind == STATS_PACKETS and len(f) >= 30:
        v = struct.unpack_from("<7I", f, 2)
        return dict(zip(("recv", "sent", "sent_flood", "sent_direct", "recv_flood", "recv_direct",
                         "recv_errors"), v))
    raise NodeError("short stats frame")


def parse_batt_storage(f: bytes) -> Dict[str, Any]:
    if len(f) < 11:
        raise NodeError("short battery and storage frame")
    mv, used, total = struct.unpack_from("<HII", f, 1)
    return {"battery_mv": mv, "storage_used_kb": used, "storage_total_kb": total}


def parse_contact(f: bytes) -> Dict[str, Any]:
    """RESP_CONTACT: code, public key (32), type, flags, out path len, out path (64), name (32),
    last advert time, lat, lon, lastmod. Only key, type and name are read."""
    if len(f) < 132:
        raise NodeError("short contact frame")
    return {"public_key": f[1:33].hex(), "type": ADV_TYPES.get(f[33], "other"), "name": _cstr(f[100:132])}


# -- what the helper and the sampler ask -------------------------------------------------------

def app_start(c: Conn, with_position: bool = False) -> Dict[str, Any]:
    f = c.request(bytes([CMD_APP_START, PROTOCOL_VERSION, 0, 0, 0, 0, 0, 0]) + APP_NAME, (RESP_SELF_INFO,))
    return parse_self_info(f, with_position)


def device_query(c: Conn) -> Dict[str, Any]:
    return parse_device_info(c.request(bytes([CMD_DEVICE_QUERY, PROTOCOL_VERSION]), (RESP_DEVICE_INFO,)))


def stats(c: Conn) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for kind in (STATS_CORE, STATS_RADIO, STATS_PACKETS):
        out.update(parse_stats(c.request(bytes([CMD_GET_STATS, kind]), (RESP_STATS,))))
    return out


def batt_storage(c: Conn) -> Dict[str, Any]:
    return parse_batt_storage(c.request(bytes([CMD_GET_BATT_AND_STORAGE]), (RESP_BATT_AND_STORAGE,)))


def contacts(c: Conn) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    c.stream(bytes([CMD_GET_CONTACTS]), RESP_CONTACT, RESP_END_OF_CONTACTS,
             lambda f: out.append(parse_contact(f)))
    return out


def set_name(c: Conn, name: str) -> None:
    c.ok(bytes([CMD_SET_ADVERT_NAME]) + name.encode("utf-8"))


def set_radio(c: Conn, freq_khz: int, bw_hz: int, sf: int, cr: int, repeat: bool) -> None:
    c.ok(bytes([CMD_SET_RADIO_PARAMS]) + struct.pack("<IIBBB", freq_khz, bw_hz, sf, cr, int(repeat)))


def set_tx_power(c: Conn, dbm: int) -> None:
    c.ok(bytes([CMD_SET_RADIO_TX_POWER]) + struct.pack("<b", dbm))


def set_position(c: Conn, lat_e6: int, lon_e6: int) -> None:
    c.ok(bytes([CMD_SET_ADVERT_LATLON]) + struct.pack("<ii", lat_e6, lon_e6))


def send_advert(c: Conn, flood: bool) -> None:
    c.ok(bytes([CMD_SEND_SELF_ADVERT, 1 if flood else 0]))


def look(host: str, port: int, timeout: float = 4.0) -> Optional[Dict[str, Any]]:
    """Self info and device info in one go; None when the node cannot be reached."""
    try:
        with Conn(host, port, timeout) as c:
            info = app_start(c)
            info.update(device_query(c))
            return info
    except NodeError:
        return None
