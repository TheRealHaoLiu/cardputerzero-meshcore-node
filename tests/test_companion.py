"""The companion protocol client, against a pretend node (conftest.FakeNode)."""

import socket
import struct

import pytest

from conftest import FakeNode, contact, self_info
from meshcore_node import companion


def test_look_reads_self_and_device_info_skipping_pushes():
    node = FakeNode()
    info = companion.look("127.0.0.1", node.port)
    assert info["name"] == "TRHL node" and info["firmware"] == "v1.19.0" and info["build_date"] == "3 Dec 2026"
    assert (info["freq_mhz"], info["bw_khz"], info["sf"], info["cr"]) == (869.618, 62.5, 8, 5)
    assert (info["tx_power"], info["max_tx_power"]) == (20, 22)
    assert info["public_key"].startswith("2974") and info["position_set"] is False
    assert "lat" not in info and "lon" not in info
    assert [p[0] for p in node.seen] == [1, 22]  # app start, device query: nothing that changes anything


def test_position_only_when_asked():
    node = FakeNode()
    node.state.update(lat=12345678, lon=-98765432)  # made up
    with companion.Conn("127.0.0.1", node.port) as c:
        plain = companion.app_start(c)
        full = companion.app_start(c, with_position=True)
    assert plain["position_set"] is True and "lat" not in plain
    assert (full["lat"], full["lon"]) == (12.345678, -98.765432)


def test_stats_and_storage():
    node = FakeNode()
    with companion.Conn("127.0.0.1", node.port) as c:
        st = companion.stats(c)
        bs = companion.batt_storage(c)
    assert st["noise_floor"] == -111 and st["last_rssi"] == -87 and st["last_snr"] == 9.25
    assert st["tx_air_s"] == 2160 and st["uptime_s"] == 3600 * 76
    assert (st["recv"], st["sent"], st["recv_flood"], st["recv_direct"], st["recv_errors"]) == (6551, 412, 5000, 1551, 7)
    assert bs == {"battery_mv": 0, "storage_used_kb": 212, "storage_total_kb": 1024}


def test_contacts_type_and_name_only():
    node = FakeNode()
    node.contacts = [contact(b"\x01" * 32, 2, "RDU-Hilltop-Rpt", lat=35000000, lon=-78000000),
                     contact(b"\x02" * 32, 1, "TRHL-TDeck"), contact(b"\x03" * 32, 3, "Room")]
    with companion.Conn("127.0.0.1", node.port) as c:
        got = companion.contacts(c)
    assert got == [{"public_key": "01" * 32, "type": "repeater", "name": "RDU-Hilltop-Rpt"},
                   {"public_key": "02" * 32, "type": "companion", "name": "TRHL-TDeck"},
                   {"public_key": "03" * 32, "type": "room", "name": "Room"}]


def test_unreachable_and_silent():
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    port = ls.getsockname()[1]
    ls.close()
    assert companion.look("127.0.0.1", port, timeout=0.5) is None
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)
    assert companion.look("127.0.0.1", silent.getsockname()[1], timeout=0.5) is None


def test_error_and_disabled_frames():
    node = FakeNode()
    node.refuse.add(8)
    with companion.Conn("127.0.0.1", node.port) as c:
        with pytest.raises(companion.NodeError, match="refused by the node"):
            companion.set_name(c, "x")


def test_parse_skips_noise_and_splits_frames():
    buf = b"xx>" + struct.pack("<H", 2) + b"ab>" + struct.pack("<H", 1) + b"c>" + struct.pack("<H", 9)
    frames, rest = companion.parse(buf)
    assert frames == [b"ab", b"c"] and rest.startswith(b">")


def test_short_frames_refused():
    with pytest.raises(companion.NodeError):
        companion.parse_self_info(self_info()[:40])
    with pytest.raises(companion.NodeError):
        companion.parse_stats(bytes([24, 1, 0]))
