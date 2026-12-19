"""The store and the sampler: flush every 10 minutes and on stop, prune once a day by "Keep for",
the off switch, and a reader on a read-only connection while the sampler writes."""

import sqlite3
import sys
import threading

import pytest

from conftest import make_paths
from meshcore_node import appsettings, collect, sampler, store
from meshcore_node.store import Store


@pytest.fixture
def paths(tmp_path):
    p = make_paths(tmp_path)
    p.data_dir.mkdir()
    return p


def make(paths, clock):
    s = Store(paths.store)
    n = {"i": 0}

    def gather(with_contacts):
        n["i"] += 1
        row = {"rx": n["i"] * 10, "nf": -110}
        if with_contacts:
            row["ct"] = 5
        return row
    return s, sampler.Sampler(paths, s, gather, now=lambda: clock["t"])


def test_holds_in_memory_then_flushes_every_10_minutes(paths):
    clock = {"t": 1_000_000.0}
    s, sm = make(paths, clock)
    for _ in range(10):
        sm.tick()
        clock["t"] += 60
    assert s.count() == 0 and len(sm.pending) == 10  # nothing written for 10 minutes
    sm.tick()  # 10 minutes after the start: one transaction
    assert s.count() == 11 and sm.pending == []
    rows = s.read(0)
    assert [d["rx"] for _, d in rows] == list(range(10, 111, 10))
    assert [t for t, _ in rows] == [1_000_000 + 60 * i for i in range(11)]
    assert "ct" in rows[0][1] and "ct" not in rows[1][1] and "ct" in rows[5][1]  # contacts every 5


def test_clean_stop_flushes(paths):
    clock = {"t": 1_000_000.0}
    s, sm = make(paths, clock)
    sm.tick()
    clock["t"] += 60
    sm.tick()
    assert s.count() == 0
    assert sm.stop() == 2 and s.count() == 2


def test_prune_once_a_day_by_keep_for(paths):
    clock = {"t": 10_000_000.0}
    s = Store(paths.store)
    day = 86400
    s.write([(int(clock["t"] - d * day - 5), {"rx": d}) for d in range(0, 12)])
    st = appsettings.load(paths)
    st["keep_days"] = 7
    appsettings.save(paths, st)
    sm = sampler.Sampler(paths, s, lambda c: {}, now=lambda: clock["t"])
    sm.tick()  # first tick: pending row, so no prune yet
    sm.flush()
    sm.tick()
    assert sorted(d["rx"] for _, d in s.read(0) if "rx" in d) == list(range(0, 7))
    assert s.get_meta("last_prune") == str(int(clock["t"]))
    # not again until a day later, even across a restart
    s.write([(int(clock["t"] - 30 * day), {"rx": 99})])
    sm2 = sampler.Sampler(paths, s, lambda c: {}, now=lambda: clock["t"] + 3600)
    sm2.tick(); sm2.flush(); sm2.tick()
    assert any(d.get("rx") == 99 for _, d in s.read(0))
    sm3 = sampler.Sampler(paths, s, lambda c: {}, now=lambda: clock["t"] + day + 1)
    sm3.tick(); sm3.flush(); sm3.tick()
    assert not any(d.get("rx") == 99 for _, d in s.read(0))


def test_off_switch_writes_nothing(paths, monkeypatch, capsys):
    st = appsettings.load(paths)
    st["record"] = False
    appsettings.save(paths, st)
    monkeypatch.setattr(sampler, "Paths", lambda: paths)
    assert sampler.main([]) == 0
    assert not paths.store.exists()
    assert "off" in capsys.readouterr().out


def test_off_switch_action_stops_and_disables(env):
    actions, paths, runner, _ = env
    actions.call("stats_record", {"value": False})
    assert runner.calls[-1] == ["systemctl", "disable", "--now", "cardputerzero-meshcore-sampler.service"]
    assert appsettings.load(paths)["record"] is False
    actions.call("stats_record", {"value": True})
    assert runner.calls[-1] == ["systemctl", "enable", "--now", "cardputerzero-meshcore-sampler.service"]
    actions.call("stats_keep", {"days": 30})
    assert appsettings.load(paths)["keep_days"] == 30
    for bad in (0, 2, 7.0, "7", True, 365):
        with pytest.raises(Exception):
            actions.call("stats_keep", {"days": bad})


def test_reader_reads_while_writer_writes(paths):
    s = Store(paths.store)
    s.write([(i, {"rx": i}) for i in range(100)])
    errors, counts = [], []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            rows = store.read_recent(paths.store, 0)
            if rows is None:
                errors.append("unreadable")
            else:
                counts.append(len(rows))
    t = threading.Thread(target=reader, daemon=True)  # a failure below can never hang the run
    t.start()
    try:
        for k in range(30):
            s.write([(1000 + k * 10 + i, {"rx": i}) for i in range(10)])
    except sqlite3.OperationalError as exc:
        # Known on macOS only (sqlite 3.54, writer and read-only reader in ONE process): the write
        # sometimes fails with "disk I/O error" (9 of 40 runs measured; 0 of 40 on trixie's
        # sqlite 3.46.1). Cause not proven. On the device the tile and the recorder are separate
        # processes (tests/container-upgrade.sh checks that case). On Linux it fails hard.
        if sys.platform == "darwin" and "disk I/O error" in str(exc):
            pytest.xfail(f"known macOS in-process sqlite case, cause unproven: {exc}")
        raise
    finally:
        stop.set()
        t.join(5)
    assert errors == [] and counts and min(counts) >= 100
    ro = sqlite3.connect(f"file:{paths.store}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("DELETE FROM samples")  # the reader cannot write


def test_rate_handles_counter_reset():
    rows = [(0, {"rx": 100}), (60, {"rx": 130}), (120, {"rx": 5}), (180, {"rx": 20})]
    assert store.rate(rows, "rx") == [(60, 30.0), (120, 5.0), (180, 15.0)]


def test_no_position_in_a_sample(env, node):
    actions, paths, runner, _ = env
    node.state.update(lat=11111111, lon=22222222)
    row = collect.sample(paths, runner.run, True)
    text = str(row)
    assert "11.11" not in text and "22.22" not in text and "11111111" not in text and "lat" not in text
