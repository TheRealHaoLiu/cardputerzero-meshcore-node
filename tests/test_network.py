"""The network model: reach, allowed lists, the metrics port, the hidden listener, interfaces."""

import json

import pytest
import yaml

from meshcore_node import appsettings, proxycfg, validate


def binds(paths):
    cfg = yaml.safe_load(paths.proxy_conf.read_text())
    return {ln["name"]: ln["bind"] for ln in cfg["listeners"]}, cfg["metrics"]["bind"]


def test_reach_opens_on_interfaces_firewall_first_then_proxy(env):
    actions, paths, runner, _ = env
    actions.call("port_reach", {"name": "meshterm", "interfaces": ["wlan0"]})
    assert binds(paths)[0]["meshterm"] == "0.0.0.0:5023"
    assert actions.call("ports", {})["ports"][1]["reach"] == ["wlan0"]
    i_nft = runner.calls.index(["nft", "-f", "-"])
    i_px = runner.calls.index(["systemctl", "try-restart", "meshcore-proxy.service"])
    assert i_nft < i_px
    rules = runner.stdin[i_nft]
    assert 'iifname "wlan0" tcp dport 5023 accept' in rules
    assert "tcp dport 5023 reject with tcp reset" in rules
    assert 'iifname "wlan1"' not in rules
    # back to this device only
    actions.call("port_reach", {"name": "meshterm", "interfaces": []})
    assert binds(paths)[0]["meshterm"] == "127.0.0.1:5023"
    assert 'iifname "wlan0"' not in runner.stdin[-2]


def test_reach_keeps_the_allowed_list_and_list_narrows(env):
    actions, paths, runner, _ = env
    actions.call("allowed_set", {"name": "observer", "addresses": ["192.168.221.10"]})
    actions.call("port_reach", {"name": "observer", "interfaces": ["wlan0", "eth0", "wlan0"]})
    p = actions.call("ports", {})["ports"][0]
    assert p["reach"] == ["eth0", "wlan0"] and p["allowed"] == ["192.168.221.10/32"]
    rules = [s for c, s in zip(runner.calls, runner.stdin) if c == ["nft", "-f", "-"]][-1]
    assert 'iifname { "eth0", "wlan0" } ip saddr 192.168.221.10/32 tcp dport 5022 accept' in rules


def test_absent_interface_is_valid(env):
    actions, paths, _, _ = env
    actions.call("port_reach", {"name": "observer", "interfaces": ["usb0"]})  # not on this device
    assert actions.call("ports", {})["ports"][0]["reach"] == ["usb0"]


@pytest.mark.parametrize("bad", [["lo"], ["wlan0 accept"], ['wl"an0'], ["a" * 16], [""], "wlan0",
                                 None, [5], ["x"] * 9, ["../x"]])
def test_bad_reach_refused(env, bad):
    actions, paths, runner, _ = env
    before = paths.proxy_conf.read_text()
    with pytest.raises(validate.Invalid):
        actions.call("port_reach", {"name": "observer", "interfaces": bad})
    with pytest.raises(validate.Invalid):
        actions.call("metrics_reach", {"interfaces": bad})
    assert paths.proxy_conf.read_text() == before and runner.calls == []


def test_hidden_listener_cannot_be_touched(env):
    actions, paths, _, _ = env
    for cmd, args in (("port_update", {"role": "observer"}), ("port_remove", {}),
                      ("port_reach", {"interfaces": ["wlan0"]}), ("allowed_set", {"addresses": []})):
        with pytest.raises(validate.Invalid):
            actions.call(cmd, {"name": "cardputerzero-tool", **args})
    assert binds(paths)[0]["cardputerzero-tool"] == "127.0.0.1:5991"


def test_reserved_ports_refused_with_reason(env):
    actions = env[0]
    for p in (5990, 5991):
        with pytest.raises(validate.Invalid, match="kept for the node and this app"):
            actions.call("port_add", {"port": p})
        with pytest.raises(validate.Invalid):
            actions.call("metrics_port", {"port": p})


def test_port_5000_is_free_now(env):
    actions, paths, _, _ = env
    n = actions.call("port_add", {"port": 5000, "role": "admin"})["name"]
    assert binds(paths)[0][n] == "127.0.0.1:5000"


def test_metrics_port_reach_and_list(env):
    actions, paths, runner, _ = env
    actions.call("metrics_reach", {"interfaces": ["wlan0"]})
    assert binds(paths)[1] == "0.0.0.0:9091"
    actions.call("metrics_allowed", {"addresses": ["192.168.221.5"]})
    m = actions.call("ports", {})["metrics"]
    assert m["reach"] == ["wlan0"] and m["allowed"] == ["192.168.221.5/32"] and not m["local_only"]
    rules = [s for c, s in zip(runner.calls, runner.stdin) if c == ["nft", "-f", "-"]][-1]
    assert 'iifname "wlan0" ip saddr 192.168.221.5/32 tcp dport 9091 accept' in rules
    actions.call("metrics_port", {"port": 9100})
    assert binds(paths)[1] == "0.0.0.0:9100"
    with pytest.raises(validate.Invalid):
        actions.call("metrics_port", {"port": 5022})  # a listener has it
    with pytest.raises(validate.Invalid):
        actions.call("port_add", {"port": 9100})  # the metrics port has it


def test_settings_file_bad_entries_dropped(env):
    actions, paths, _, _ = env
    paths.state_dir.mkdir()
    paths.settings.write_text(json.dumps({
        "ports": {"observer": {"reach": ["wlan0", "bad iface"], "allowed": ["0.0.0.0/0"]},
                  "meshterm": {"reach": ["wlan1"], "allowed": ["10.0.0.0/8"]}},
        "metrics": "nonsense", "cap_removed": "explode", "record": "yes", "keep_days": 3}))
    st = appsettings.load(paths)
    assert st["ports"]["observer"] == {"reach": [], "allowed": []}  # one bad item drops the list
    assert st["ports"]["meshterm"] == {"reach": ["wlan1"], "allowed": ["10.0.0.0/8"]}
    assert st["metrics"] == {"reach": [], "allowed": []}
    assert (st["cap_removed"], st["record"], st["keep_days"]) == ("restore", True, 7)


def test_interfaces(env):
    actions, paths, runner, _ = env
    runner.replies[("nmcli",)] = (0, "wlan1:connected:usb-wifi-TheSingularity\nlo:connected (externally):lo\n"
                                     "44\\:0F\\:B4\\:47\\:1E\\:D1:disconnected:\neth0:unavailable:\n"
                                     "wlan0:unmanaged:\n")
    got = actions.call("interfaces", {})["interfaces"]
    assert [(i["name"], i["up"], i["network"]) for i in got] == [
        ("eth0", False, ""), ("wlan0", False, ""), ("wlan1", True, "usb-wifi-TheSingularity")]
    runner.replies[("nmcli",)] = (127, "not installed")
    assert [i["name"] for i in actions.call("interfaces", {})["interfaces"]] == ["eth0", "wlan0", "wlan1"]


def test_tool_endpoint_and_metrics_url(env):
    _, paths, _, _ = env
    assert proxycfg.tool_endpoint(paths) == ("127.0.0.1", 5991)
    assert proxycfg.metrics_url(paths) == "http://127.0.0.1:9091/metrics"
