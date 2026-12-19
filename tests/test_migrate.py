"""The 0.2.0 migration on files shaped like Hao's device: applied once, kept listeners exactly,
copies first, a second run changes nothing, and it refuses what it does not understand."""

import json

import pytest
import yaml

from conftest import NODE_CONF_010, PROXY_YAML_010, make_paths
from meshcore_node import appsettings, confile, migrate


@pytest.fixture
def old(tmp_path):
    paths = make_paths(tmp_path)
    paths.node_conf.write_text(NODE_CONF_010)
    paths.proxy_conf.write_text(PROXY_YAML_010)
    return paths


def snapshot(paths):
    return {p.name: p.read_bytes() for p in sorted(paths.node_conf.parent.iterdir()) if p.is_file()}


def test_migration_applies_once(old):
    before = yaml.safe_load(PROXY_YAML_010)
    done = migrate.migrate(old)
    assert len(done) == 2 and "edited in place (comments kept)" in done[0]
    cfg = yaml.safe_load(old.proxy_conf.read_text())
    assert cfg["upstream"]["address"] == "127.0.0.1:5990"
    assert cfg["listeners"][:2] == before["listeners"]  # existing listeners kept exactly
    assert cfg["listeners"][2] == {"name": "cardputerzero-tool", "role": "admin", "bind": "127.0.0.1:5991",
                                   "cursor_group": "cardputerzero-tool", "replay_rx_log_on_sync": False,
                                   "allow_private_key_export": False, "allow_factory_reset": False}
    assert {k: v for k, v in cfg.items() if k not in ("upstream", "listeners")} == \
        {k: v for k, v in before.items() if k not in ("upstream", "listeners")}
    text = old.proxy_conf.read_text()
    assert '# Pinned: mhutchinson/meshcore-proxy v0.1.0' in text and "# MeshTerm on the Zero's own screen" in text
    assert confile.read(old.node_conf)["tcp_port"] == "5990"
    assert old.node_conf.read_text().startswith(NODE_CONF_010)  # appended, nothing else changed
    # copies of the files as they were
    assert old.proxy_conf.with_name("proxy.yaml.pre-0.2.0").read_text() == PROXY_YAML_010
    assert old.node_conf.with_name("meshcore.conf.pre-0.2.0").read_text() == NODE_CONF_010


def test_second_run_changes_nothing(old):
    migrate.migrate(old)
    snap = snapshot(old)
    assert migrate.migrate(old) == []
    assert snapshot(old) == snap
    todo, problems = migrate.check(old)
    assert todo == {"node_port": False, "upstream": False, "tool": False} and problems == []


def test_copies_are_never_overwritten(old):
    migrate.migrate(old)
    # an administrator undoes it by hand; the next run migrates again but keeps the first copy
    old.proxy_conf.write_text(PROXY_YAML_010.replace("ring_buffer_capacity: 5000", "ring_buffer_capacity: 10"))
    migrate.migrate(old)
    assert old.proxy_conf.with_name("proxy.yaml.pre-0.2.0").read_text() == PROXY_YAML_010


def test_listeners_not_last_falls_back_to_rewrite(old):
    text = PROXY_YAML_010 + "\nextra_after: {a: 1}\n"
    old.proxy_conf.write_text(text)
    done = migrate.migrate(old)
    assert "rewritten (comments dropped)" in done[0]
    cfg = yaml.safe_load(old.proxy_conf.read_text())
    assert cfg["extra_after"] == {"a": 1} and cfg["listeners"][-1]["name"] == "cardputerzero-tool"


@pytest.mark.parametrize("change,why", [
    (("node", "tcp_port = 6000\n"), "tcp_port is 6000"),
    (("proxy", ('address: "127.0.0.1:5000"', 'address: "10.0.0.5:5000"')), "upstream is 10.0.0.5:5000"),
    (("proxy", ('bind: "127.0.0.1:5022"', 'bind: "127.0.0.1:5991"')), "already uses port 5991"),
    (("proxy", ('bind: "127.0.0.1:9091"', 'bind: "127.0.0.1:5990"')), "metrics port"),
])
def test_refuses_what_it_does_not_understand(old, change, why):
    where, what = change
    if where == "node":
        old.node_conf.write_text(NODE_CONF_010 + what)
    else:
        old.proxy_conf.write_text(PROXY_YAML_010.replace(*what))
    snap = snapshot(old)
    with pytest.raises(RuntimeError, match=why):
        migrate.migrate(old)
    assert snapshot(old) == snap  # nothing changed


def test_fresh_defaults_need_nothing(tmp_path):
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "packaging"
    paths = make_paths(tmp_path)
    paths.node_conf.write_text((root / "meshcore.conf.default").read_text())
    paths.proxy_conf.write_text((root / "proxy-config.yaml.default").read_text())
    assert migrate.migrate(paths) == []
    cfg = yaml.safe_load(paths.proxy_conf.read_text())
    assert [(ln["name"], ln["bind"], ln["role"]) for ln in cfg["listeners"]] == [
        ("access-1", "127.0.0.1:5000", "admin"), ("cardputerzero-tool", "127.0.0.1:5991", "admin")]
    assert cfg["upstream"]["address"] == "127.0.0.1:5990"
    assert all(ln["allow_private_key_export"] is False and ln["allow_factory_reset"] is False
               for ln in cfg["listeners"])
    conf = confile.read(paths.node_conf)
    assert conf["tcp_port"] == "5990" and conf["ble_pairing"] == "passkey"


def test_allowed_json_folded(old):
    old.state_dir.mkdir()
    (old.state_dir / "allowed.json").write_text(json.dumps({"observer": ["10.0.0.1"], "bad": ["nope"]}))
    migrate.migrate(old)
    assert appsettings.load(old)["ports"] == {"observer": {"reach": [], "allowed": ["10.0.0.1/32"]}}
    assert not (old.state_dir / "allowed.json").exists()
    assert (old.state_dir / "allowed.json.pre-0.2.0").exists()
