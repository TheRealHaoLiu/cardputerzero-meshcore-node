"""Every action of the helper, and the inputs it must refuse."""

import json
import os
import socket
import threading

import pytest
import yaml

from meshcore_node import confile, helper, nft, proxycfg, validate
from meshcore_node.actions import Actions, ActionError
from meshcore_node.config import PAIR_SECONDS


def systemctl(runner):
    return [c for c in runner.calls if c[0] == "systemctl"]


# -- unknown requests, no shell -------------------------------------------------

@pytest.mark.parametrize("cmd", ["rm", "exec", "__init__", "run", "", None, 5, ["status"]])
def test_unknown_command_refused(env, cmd):
    actions, _, runner, _ = env
    with pytest.raises(validate.Invalid):
        actions.call(cmd, {})
    assert runner.calls == []


def test_bad_argument_names_refused(env):
    actions, _, runner, _ = env
    with pytest.raises(validate.Invalid):
        actions.call("node_running", {"value": True, "extra": "x"})
    with pytest.raises(validate.Invalid):
        actions.call("node_running", {})
    with pytest.raises(validate.Invalid):
        actions.call("node_running", [])
    assert runner.calls == []


def test_actions_are_the_whole_list(env):
    actions = env[0]
    assert set(actions.ACTIONS) == {
        "status", "node_info", "node_running", "node_boot", "node_restart", "bluetooth",
        "pairing_method", "pair_open", "pair_close", "pair_status", "proxy_running", "proxy_boot",
        "ports", "port_add", "port_update", "port_remove", "allowed_set", "nft_apply"}


# -- node and proxy units --------------------------------------------------------

@pytest.mark.parametrize("cmd,unit,value,verb", [
    ("node_running", "meshcore-node.service", True, "start"),
    ("node_running", "meshcore-node.service", False, "stop"),
    ("node_boot", "meshcore-node.service", True, "enable"),
    ("node_boot", "meshcore-node.service", False, "disable"),
    ("proxy_running", "meshcore-proxy.service", True, "start"),
    ("proxy_running", "meshcore-proxy.service", False, "stop"),
    ("proxy_boot", "meshcore-proxy.service", True, "enable"),
    ("proxy_boot", "meshcore-proxy.service", False, "disable"),
])
def test_unit_actions(env, cmd, unit, value, verb):
    actions, _, runner, _ = env
    actions.call(cmd, {"value": value})
    assert runner.calls == [["systemctl", verb, unit]]


@pytest.mark.parametrize("cmd", ["node_running", "node_boot", "proxy_running", "proxy_boot",
                                 "bluetooth"])
@pytest.mark.parametrize("bad", ["true", 1, None, "; reboot"])
def test_boolean_inputs_refused(env, cmd, bad):
    actions, _, runner, _ = env
    with pytest.raises(validate.Invalid):
        actions.call(cmd, {"value": bad})
    assert runner.calls == []


def test_node_restart_and_failure(env):
    actions, _, runner, _ = env
    actions.call("node_restart", {})
    assert runner.calls == [["systemctl", "restart", "meshcore-node.service"]]
    runner.replies[("systemctl", "stop")] = (1, "Unit not found")
    with pytest.raises(ActionError):
        actions.call("node_running", {"value": False})


def test_status(env):
    actions, _, runner, _ = env
    runner.replies[("systemctl", "is-active", "meshcore-node.service")] = (0, "active")
    runner.replies[("systemctl", "is-enabled", "meshcore-node.service")] = (0, "enabled")
    runner.replies[("systemctl", "is-active", "meshcore-proxy.service")] = (3, "inactive")
    runner.replies[("systemctl", "is-enabled", "meshcore-proxy.service")] = (1, "disabled")
    st = actions.call("status", {})
    assert st == {"node_running": True, "node_boot": True, "proxy_running": False,
                  "proxy_boot": False, "bluetooth": True, "pairing_method": "justworks"}


# -- the node's settings file ----------------------------------------------------

def test_bluetooth_setting_edits_one_line_and_restarts(env):
    actions, paths, runner, _ = env
    actions.call("bluetooth", {"value": False})
    text = paths.node_conf.read_text()
    assert "ble = false" in text
    assert "# MeshCore on the CardputerZero" in text and "spi_dev = /dev/spidev0.1" in text
    assert runner.calls == [["systemctl", "try-restart", "meshcore-node.service"]]
    actions.call("bluetooth", {"value": True})
    assert paths.node_conf.read_text().count("ble =") == 1
    assert "ble = true" in paths.node_conf.read_text()


def test_pairing_method(env):
    actions, paths, _, _ = env
    actions.call("pairing_method", {"value": "passkey"})
    assert confile.read(paths.node_conf)["ble_pairing"] == "passkey"
    assert paths.node_conf.read_text().count("ble_pairing") == 1
    for bad in ("none", "", None, "passkey\nspi_dev = /etc/shadow", 7):
        with pytest.raises(validate.Invalid):
            actions.call("pairing_method", {"value": bad})
    assert confile.read(paths.node_conf)["spi_dev"] == "/dev/spidev0.1"


def test_settings_file_only_two_keys(env):
    _, paths, _, _ = env
    for key in ("spi_dev", "lora_nss", "tcp_bind", "ble\nx"):
        with pytest.raises(confile.SettingsError):
            confile.set_key(paths.node_conf, key, "true")
    with pytest.raises(confile.SettingsError):
        confile.set_key(paths.node_conf, "ble", "yes")


def test_settings_write_is_atomic(env, monkeypatch):
    _, paths, _, _ = env
    before = paths.node_conf.read_text()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        confile.set_key(paths.node_conf, "ble", "false")
    assert paths.node_conf.read_text() == before  # the old file is untouched
    assert [p.name for p in paths.node_conf.parent.glob("*.tmp")] == []  # no leftovers


def test_settings_created_if_missing(tmp_path):
    p = tmp_path / "new.conf"
    confile.set_key(p, "ble", "true")
    assert p.read_text() == "ble = true\n"
    assert oct(p.stat().st_mode & 0o777) == "0o644"


# -- pairing ---------------------------------------------------------------------

def test_pair_open_close(env):
    actions, paths, runner, clock = env
    res = actions.call("pair_open", {})
    assert res == {"seconds": PAIR_SECONDS}
    assert runner.calls == [
        ["busctl", "set-property", "org.bluez", "/org/bluez/hci0", "org.bluez.Adapter1",
         "PairableTimeout", "u", "120"],
        ["busctl", "set-property", "org.bluez", "/org/bluez/hci0", "org.bluez.Adapter1",
         "Pairable", "b", "true"]]
    assert json.loads((paths.run_dir / "pair.json").read_text())["ends"] == clock["t"] + 120
    actions.call("pair_close", {})
    assert runner.calls[-1][-3:] == ["Pairable", "b", "false"]
    assert not (paths.run_dir / "pair.json").exists()


def test_pair_status_countdown_and_code(env):
    actions, _, runner, clock = env
    runner.replies[("busctl", "get-property")] = (0, "b true")
    actions.call("pair_open", {})
    clock["t"] += 30
    runner.replies[("journalctl",)] = (0, "BLE: advertising\nBLE: pairing code 042917\n")
    st = actions.call("pair_status", {})
    assert st == {"open": True, "seconds": 90, "code": "042917"}
    jc = [c for c in runner.calls if c[0] == "journalctl"][-1]
    assert jc[:3] == ["journalctl", "-u", "meshcore-node.service"] and "@1000" in jc  # since opening
    clock["t"] += 200  # the window ended: BlueZ closes it itself, we do not report an old code
    assert actions.call("pair_status", {}) == {"open": False, "seconds": 0, "code": None}


def test_pair_status_closed_and_no_code_yet(env):
    actions, _, runner, _ = env
    runner.replies[("busctl", "get-property")] = (0, "b false")
    assert actions.call("pair_status", {})["open"] is False
    runner.replies[("busctl", "get-property")] = (0, "b true")
    actions.call("pair_open", {})
    runner.replies[("journalctl",)] = (0, "nothing relevant")
    assert actions.call("pair_status", {})["code"] is None


def test_pair_open_failure(env):
    actions, _, runner, _ = env
    runner.replies[("busctl", "set-property")] = (1, "No such object")
    with pytest.raises(ActionError):
        actions.call("pair_open", {})


# -- access ports ----------------------------------------------------------------

def test_ports_list(env):
    actions = env[0]
    ports = actions.call("ports", {})["ports"]
    assert [(p["name"], p["port"], p["role"], p["local_only"], p["allowed"]) for p in ports] == [
        ("observer", 5022, "observer", True, []), ("meshterm", 5023, "admin", True, [])]


def test_port_add_update_remove(env):
    actions, paths, runner, _ = env
    name = actions.call("port_add", {"port": 5024, "role": "chat"})["name"]
    assert name == "access-1"
    cfg = yaml.safe_load(paths.proxy_conf.read_text())
    ln = cfg["listeners"][-1]
    assert ln == {"name": "access-1", "role": "chat", "bind": "127.0.0.1:5024", "cursor_group": "access-1"}
    assert cfg["upstream"]["address"] == "127.0.0.1:5000" and cfg["metrics"]["bind"] == "127.0.0.1:9091"
    assert ["systemctl", "try-restart", "meshcore-proxy.service"] in runner.calls
    actions.call("port_update", {"name": "access-1", "port": 5030, "role": "operator"})
    ln = yaml.safe_load(paths.proxy_conf.read_text())["listeners"][-1]
    assert ln["bind"] == "127.0.0.1:5030" and ln["role"] == "operator"
    actions.call("port_remove", {"name": "access-1"})
    assert [p["name"] for p in actions.call("ports", {})["ports"]] == ["observer", "meshterm"]


def test_admin_port_never_gets_dangerous_flags_on(env):
    actions, paths, _, _ = env
    n = actions.call("port_add", {"port": 5040, "role": "admin"})["name"]
    ln = yaml.safe_load(paths.proxy_conf.read_text())["listeners"][-1]
    assert ln["allow_private_key_export"] is False and ln["allow_factory_reset"] is False
    actions.call("port_update", {"name": "observer", "role": "admin"})
    ln = yaml.safe_load(paths.proxy_conf.read_text())["listeners"][0]
    assert ln["allow_private_key_export"] is False and ln["allow_factory_reset"] is False


@pytest.mark.parametrize("bad", [0, 80, 1023, 65536, 5000, 9091, -1, "5024", 5024.5, None, True,
                                 5022, 5023])
def test_bad_ports_refused(env, bad):
    actions, paths, runner, _ = env
    before = paths.proxy_conf.read_text()
    with pytest.raises(validate.Invalid):
        actions.call("port_add", {"port": bad})
    assert paths.proxy_conf.read_text() == before and runner.calls == []


@pytest.mark.parametrize("bad", ["root", "", "Observer", None, "observer\n", "owner", 3])
def test_bad_roles_refused(env, bad):
    actions, paths, _, _ = env
    before = paths.proxy_conf.read_text()
    with pytest.raises(validate.Invalid):
        actions.call("port_add", {"port": 5024, "role": bad})
    if bad is not None:  # None means "leave the permission as it is"
        with pytest.raises(validate.Invalid):
            actions.call("port_update", {"name": "observer", "role": bad})
    assert paths.proxy_conf.read_text() == before


@pytest.mark.parametrize("bad", ["../etc", "", "a b", "x;y", None, "UPPER", "no-such-port"])
def test_bad_names_refused(env, bad):
    actions, _, _, _ = env
    for cmd, args in (("port_update", {"port": 5030}), ("port_remove", {}),
                      ("allowed_set", {"addresses": []})):
        with pytest.raises(validate.Invalid):
            actions.call(cmd, {"name": bad, **args})


def test_port_in_use_refused(env):
    actions, _, _, _ = env
    with pytest.raises(validate.Invalid):
        actions.call("port_update", {"name": "observer", "port": 5023})
    actions.call("port_update", {"name": "observer", "port": 5022})  # its own port is fine


def test_allowed_set_and_clear(env):
    actions, paths, runner, _ = env
    actions.call("allowed_set", {"name": "observer",
                                 "addresses": ["192.168.71.5", "10.0.0.0/8", "10.0.0.0/8", "fd00::1"]})
    assert actions.call("ports", {})["ports"][0]["allowed"] == ["192.168.71.5/32", "10.0.0.0/8", "fd00::1/128"]
    assert not any(c[:2] == ["systemctl", "try-restart"] for c in runner.calls)
    actions.call("allowed_set", {"name": "observer", "addresses": []})
    assert actions.call("ports", {})["ports"][0]["allowed"] == []
    assert json.loads((paths.state_dir / "allowed.json").read_text()) == {}


@pytest.mark.parametrize("bad", ["", "not an ip", "999.1.1.1", "10.0.0.0/33", "0.0.0.0/0", "::/0",
                                 "1.2.3.4; rm -rf /", "10.0.0.1 accept", None, 5, ["x"]])
def test_bad_addresses_refused(env, bad):
    actions, paths, runner, _ = env
    arg = bad if isinstance(bad, list) else [bad]
    with pytest.raises(validate.Invalid):
        actions.call("allowed_set", {"name": "observer", "addresses": arg})
    assert not (paths.state_dir / "allowed.json").exists() and runner.calls == []


def test_address_list_must_be_a_short_list(env):
    actions = env[0]
    with pytest.raises(validate.Invalid):
        actions.call("allowed_set", {"name": "observer", "addresses": "10.0.0.1"})
    with pytest.raises(validate.Invalid):
        actions.call("allowed_set", {"name": "observer",
                                     "addresses": [f"10.0.{i}.1" for i in range(40)]})


def test_removing_a_port_drops_its_list(env):
    actions, paths, _, _ = env
    n = actions.call("port_add", {"port": 5024})["name"]
    actions.call("allowed_set", {"name": n, "addresses": ["10.1.1.1"]})
    actions.call("port_remove", {"name": n})
    assert json.loads((paths.state_dir / "allowed.json").read_text()) == {}


# -- nftables ruleset ------------------------------------------------------------

def test_nft_ruleset_rules_only_for_listed_network_ports():
    ports = [
        {"name": "a", "port": 5022, "local_only": True, "allowed": ["10.0.0.1/32"]},   # loopback: none
        {"name": "b", "port": 5024, "local_only": False, "allowed": []},               # empty: none
        {"name": "c", "port": 5025, "local_only": False, "allowed": ["192.168.71.0/24", "fd00::/8"]},
    ]
    text = nft.ruleset(ports)
    assert "tcp dport 5022" not in text and "tcp dport 5024" not in text
    assert "tcp dport 5025 ip saddr { 192.168.71.0/24 } accept" in text
    assert "tcp dport 5025 ip6 saddr { fd00::/8 } accept" in text
    assert "tcp dport 5025 reject with tcp reset" in text
    assert text.index("accept") < text.index("reject")  # listed addresses are accepted first
    assert text.startswith("add table inet cardputerzero_meshcore_node\ndelete table inet")


def test_nft_ruleset_empty_just_drops_the_table():
    assert nft.ruleset([]) == ("add table inet cardputerzero_meshcore_node\n"
                               "delete table inet cardputerzero_meshcore_node\n")


def test_nft_apply_feeds_ruleset_on_stdin(env):
    actions, _, runner, _ = env
    actions.call("nft_apply", {})
    i = runner.calls.index(["nft", "-f", "-"])
    assert runner.stdin[i].startswith("add table inet cardputerzero_meshcore_node")
    runner.replies[("nft",)] = (1, "Error: syntax")
    with pytest.raises(ActionError):
        actions.call("nft_apply", {})


# -- node info --------------------------------------------------------------------

def test_node_info_bluez_connected(env):
    actions, _, runner, _ = env
    objs = {"data": [{"/org/bluez/hci0/dev_AA": {"org.bluez.Device1": {
        "Alias": {"type": "s", "data": "iPhone"}, "Connected": {"type": "b", "data": True}}},
        "/org/bluez/hci0/dev_BB": {"org.bluez.Device1": {
            "Alias": {"type": "s", "data": "Keyboard"}, "Connected": {"type": "b", "data": False}}}}]}
    runner.replies[("busctl", "--json=short")] = (0, json.dumps(objs))
    assert actions.call("node_info", {})["connected"] == ["iPhone"]


# -- the socket protocol ----------------------------------------------------------

def test_socket_protocol_end_to_end(env):
    import tempfile
    actions = env[0]
    path = os.path.join(tempfile.mkdtemp(prefix="mcn"), "h.sock")  # a short path: AF_UNIX limit
    ls = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    ls.bind(path)
    ls.listen(2)
    srv = helper.Server(ls, actions, idle=0.5)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    from meshcore_node.client import Client, HelperError
    c = Client(path)
    assert c.call("ports")["ports"][0]["name"] == "observer"
    with pytest.raises(HelperError):
        c.call("port_add", port=22)
    with pytest.raises(HelperError):
        c.call("shell", command="id")
    c.sock.sendall(b"not json\n")
    assert json.loads(c.sock.recv(1000))["ok"] is False
    c.sock.sendall(b"[1,2]\n")
    assert json.loads(c.sock.recv(1000))["ok"] is False
    c.close()
    t.join(5)
    assert not t.is_alive()  # idle: the helper exits, systemd starts it again on demand
