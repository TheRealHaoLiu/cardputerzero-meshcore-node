"""The node's own settings through the helper, against a fake companion endpoint: each command
and each refused input. Coordinates here are made up."""

import struct

import pytest

from meshcore_node import validate
from meshcore_node.actions import ActionError


def sent(node, code):
    return [p for p in node.seen if p[0] == code]


def test_set_name(env, node):
    actions = env[0]
    actions.call("node_set_name", {"name": "🦆TRHL-Zero 2"})
    assert sent(node, 8)[-1] == bytes([8]) + "🦆TRHL-Zero 2".encode()
    assert node.state["name"] == "🦆TRHL-Zero 2"


@pytest.mark.parametrize("bad", ["", "   ", "a" * 32, "é" * 16, "tab\there", "nl\n", None, 5, ["x"]])
def test_bad_names_refused(env, node, bad):
    with pytest.raises(validate.Invalid):
        env[0].call("node_set_name", {"name": bad})
    assert sent(node, 8) == []


def test_set_radio_keeps_client_repeat(env, node):
    node.state["repeat"] = 1
    env[0].call("node_set_radio", {"freq": 910.525, "bw": 250, "sf": 10, "cr": 7})
    p = sent(node, 11)[-1]
    assert struct.unpack_from("<IIBBB", p, 1) == (910525, 250000, 10, 7, 1)
    assert sent(node, 22)  # it asked for the repeat setting first


@pytest.mark.parametrize("args", [
    {"freq": 149.9, "bw": 62.5, "sf": 8, "cr": 5}, {"freq": 2500.1, "bw": 62.5, "sf": 8, "cr": 5},
    {"freq": 869.618, "bw": 63, "sf": 8, "cr": 5}, {"freq": 869.618, "bw": 62.5, "sf": 4, "cr": 5},
    {"freq": 869.618, "bw": 62.5, "sf": 13, "cr": 5}, {"freq": 869.618, "bw": 62.5, "sf": 8, "cr": 9},
    {"freq": 869.618, "bw": 62.5, "sf": 8, "cr": 4}, {"freq": "869", "bw": 62.5, "sf": 8, "cr": 5},
    {"freq": float("nan"), "bw": 62.5, "sf": 8, "cr": 5}, {"freq": 869.618, "bw": 62.5, "sf": 8.0, "cr": 5},
    {"freq": 869.618, "bw": 62.5, "sf": True, "cr": 5}, {"freq": 869.618, "bw": 62.5, "sf": 8},
])
def test_bad_radio_refused(env, node, args):
    with pytest.raises(validate.Invalid):
        env[0].call("node_set_radio", args)
    assert sent(node, 11) == []


def test_node_refusal_is_reported(env, node):
    node.refuse.add(11)
    with pytest.raises(ActionError, match="refused by the node"):
        env[0].call("node_set_radio", {"freq": 869.618, "bw": 62.5, "sf": 8, "cr": 5})


def test_tx_power(env, node):
    env[0].call("node_set_tx_power", {"dbm": -9})
    env[0].call("node_set_tx_power", {"dbm": 22})
    assert [struct.unpack_from("<b", p, 1)[0] for p in sent(node, 12)] == [-9, 22]
    for bad in (-10, 23, 10.5, "20", None, True):
        with pytest.raises(validate.Invalid):
            env[0].call("node_set_tx_power", {"dbm": bad})
    assert len(sent(node, 12)) == 2


def test_position(env, node):
    actions = env[0]
    assert actions.call("node_position", {}) == {"set": False, "lat": 0.0, "lon": 0.0}
    actions.call("node_set_position", {"lat": 12.5, "lon": -45.25})
    assert struct.unpack_from("<ii", sent(node, 14)[-1], 1) == (12500000, -45250000)
    assert actions.call("node_position", {}) == {"set": True, "lat": 12.5, "lon": -45.25}
    info = actions.call("node_info", {})
    assert info["position_set"] is True and "lat" not in info and "lon" not in info
    live = actions.call("stats_live", {})
    assert "lat" not in str(live) and "12.5" not in str(live)
    for bad in ({"lat": 91, "lon": 0}, {"lat": 0, "lon": -180.5}, {"lat": "1", "lon": 0},
                {"lat": float("inf"), "lon": 0}, {"lat": 1}):
        with pytest.raises(validate.Invalid):
            actions.call("node_set_position", bad)
    assert len(sent(node, 14)) == 1


def test_send_advert(env, node):
    env[0].call("node_send_advert", {"flood": False})
    env[0].call("node_send_advert", {"flood": True})
    assert sent(node, 7) == [bytes([7, 0]), bytes([7, 1])]
    with pytest.raises(validate.Invalid):
        env[0].call("node_send_advert", {"flood": "yes"})


def test_node_unreachable(env):
    actions, paths, _, _ = env
    paths.proxy_conf.write_text(paths.proxy_conf.read_text().replace("127.0.0.1:5991", "127.0.0.1:1"))
    with pytest.raises(ActionError, match="cannot reach the node"):
        actions.call("node_set_name", {"name": "x"})


def test_nothing_dangerous_is_ever_sent(env, node):
    a = env[0]
    a.call("node_info", {})
    a.call("stats_live", {"contacts": True})
    a.call("node_set_name", {"name": "n"})
    a.call("node_set_radio", {"freq": 869.618, "bw": 62.5, "sf": 8, "cr": 5})
    a.call("node_set_tx_power", {"dbm": 10})
    a.call("node_set_position", {"lat": 1, "lon": 2})
    a.call("node_send_advert", {"flood": False})
    assert {p[0] for p in node.seen} <= {1, 4, 7, 8, 11, 12, 14, 20, 22, 56}
    assert not {23, 24, 51, 19} & {p[0] for p in node.seen}  # key export/import, factory reset, reboot


def test_stats_live(env, node):
    actions, paths, runner, clock = env
    paths.proxy_paths.write_text('{"records": [{"pub_key_hex": "' + "01" * 32 + '", "recv_timestamp": 990,'
                                 ' "path_len": 0, "path_hex": "", "last_snr": 46, "last_rssi": -60},'
                                 ' {"pub_key_hex": "ab", "recv_timestamp": 900, "path_len": 66,'
                                 ' "path_hex": "", "last_snr": -13, "last_rssi": -110}]}')
    from conftest import contact
    node.contacts = [contact(b"\x01" * 32, 2, "TRHL-Tree")]
    live = actions.call("stats_live", {"contacts": True})
    assert live["self"]["name"] == "TRHL node" and live["stats"]["noise_floor"] == -111
    assert live["contact_counts"] == {"total": 1, "repeater": 1, "room": 0, "companion": 0, "sensor": 0}
    assert live["heard"][0] == {"name": "TRHL-Tree", "snr": 11.5, "rssi": -60, "hops": 0, "ago": 10}
    assert live["heard"][1]["hops"] == 2 and live["heard"][1]["name"] == "ab"
    assert [p["port"] for p in live["ports"]] == [5022, 5023]
    clock["t"] += 30
    node.state  # same counters: rate 0 over 30 s
    live = actions.call("stats_live", {})
    assert live["rates"] == {"recv": 0.0, "sent": 0.0, "recv_errors": 0.0}
