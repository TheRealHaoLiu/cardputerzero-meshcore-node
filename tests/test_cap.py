"""The Cap watcher with a fake I2C device, a fake clock and a fake sleep (nothing really waits):
the next look is always on the 2k + 0.5 s grid; a miss is rechecked 0.3 s later; three failed
looks in a row stop the node, once; Keep running never reads the bus; the state file is written
only on a change; the hourly line carries the counts; nothing in the package touches the clock chip.
And the start script's ID read and writes are retried 0.3 s apart."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import make_paths
from meshcore_node import appsettings, cap

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def paths(tmp_path):
    return make_paths(tmp_path)


class World:
    """A Watcher on a fake clock. ``answers`` says, per bus read, whether the Cap answers
    (True/False); reads past the end of the script use ``default``."""

    def __init__(self, paths, policy="stop", answers=(), default=True):
        st = appsettings.load(paths)
        st["cap_removed"] = policy
        appsettings.save(paths, st)
        self.paths, self.stops, self.lines = paths, [], []
        self.t = 1000.0
        self.script, self.default = list(answers), default
        self.read_times = []
        self.sleeps = []
        self.w = cap.Watcher(paths, self.probe, lambda: self.stops.append(1), now=lambda: self.t,
                             sleep=self.sleep, log=self.lines.append)

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s

    def probe(self):
        self.read_times.append(self.t)
        ok = self.script.pop(0) if self.script else self.default
        if not ok:
            raise OSError(121, "Remote I/O error")
        return 0xA2

    def step(self):
        self.w.step()
        self.t += 2.0

    def steps(self, n):
        for _ in range(n):
            self.step()
        return self

    def set_policy(self, policy):
        st = appsettings.load(self.paths)
        st["cap_removed"] = policy
        appsettings.save(self.paths, st)

    @property
    def state(self):
        return json.loads(self.paths.cap_state.read_text())


def test_present_reads_the_id():
    assert cap.present(lambda: 0xA2) is True
    assert cap.present(lambda: 0x00) is False   # another chip at 0x43
    assert cap.present(lambda: (_ for _ in ()).throw(OSError(121, "Remote I/O error"))) is False


@pytest.mark.parametrize("now", [0.0, 0.49, 0.5, 0.51, 1.0, 1.99, 1000.0, 1000.5, 1001.3, 1779000001.77])
def test_next_look_is_on_the_grid_and_at_most_2s_ahead(now):
    t = cap.next_look(now)
    assert 0 < t - now <= 2.0
    assert (t - 0.5) / 2 == pytest.approx(round((t - 0.5) / 2), abs=1e-6)   # t = 2k + 0.5
    assert t % 1 == pytest.approx(0.5, abs=1e-6)


def test_wait_for_next_look_sleeps_in_pieces_to_the_slot(paths):
    w = World(paths)
    w.t = 1000.1
    w.w.wait_for_next_look()
    assert w.t == pytest.approx(1000.5, abs=1e-6) and max(w.sleeps) <= 0.2 + 1e-9
    w.sleeps.clear()
    w.w.wait_for_next_look()          # exactly on the slot: waits for the next one, 2 s on
    assert w.t == pytest.approx(1002.5, abs=1e-6) and max(w.sleeps) <= 0.2 + 1e-9


def test_a_clock_stepped_back_during_the_wait_does_not_stall_the_watcher(paths):
    w = World(paths)
    w.t = 5000.1
    steps = {"n": 0}
    real_sleep = w.sleep

    def sleeper(s):
        real_sleep(s)
        steps["n"] += 1
        if steps["n"] == 1:
            w.t -= 3600.0            # NTP steps the clock back an hour
    w.w.sleep = sleeper
    w.w.wait_for_next_look()
    assert w.t % 2 == pytest.approx(0.5, abs=1e-6)       # on the 2k + 0.5 grid
    assert 1400.0 < w.t < 1403.0                          # within 2 s of the new time (5000.1 - 3600 + ...)


def test_a_stopped_process_leaves_the_wait_at_once(paths):
    w = World(paths)
    w.w.alive = lambda: False
    w.w.wait_for_next_look()
    assert w.sleeps == []


def test_a_look_that_answers_reads_once(paths):
    w = World(paths).steps(5)
    assert len(w.read_times) == 5 and w.state["cap"] == "attached" and w.stops == []


def test_a_miss_is_rechecked_0_3s_later_and_recovers(paths):
    w = World(paths, answers=[False, True])
    w.w.step()
    assert len(w.read_times) == 2
    assert w.read_times[1] - w.read_times[0] == pytest.approx(0.3)
    assert w.state["cap"] == "attached" and w.stops == [] and w.w.failed == 0
    assert w.w.recovered == 1 and w.w.failed_total == 0


def test_two_failed_looks_then_an_answer_do_nothing(paths):
    w = World(paths, answers=[False, False, False, False, True])
    w.steps(3)
    assert w.stops == [] and not w.w.done and w.w.failed == 0 and w.state["cap"] == "attached"
    # and the count started over: two more failed looks still do nothing
    w.script, w.default = [False] * 4, True
    w.steps(2)
    assert w.stops == []


def test_three_failed_looks_stop_the_node_once(paths):
    w = World(paths, default=False)
    w.steps(2)
    assert w.stops == [] and not w.w.done
    w.step()
    assert w.stops == [1] and w.w.done
    assert w.state["cap"] == "missing" and w.state["action"] == "stopped the node"
    w.steps(10)                          # done: nothing more happens
    assert w.stops == [1]
    assert len(w.read_times) == 6        # 3 looks x (read + recheck)


def test_keep_running_never_reads_the_bus(paths):
    w = World(paths, policy="keep", default=False).steps(100)
    assert w.read_times == [] and w.stops == []
    assert w.state["cap"] == "unwatched"


def test_keep_to_stop_starts_polling_and_back_ends_it(paths):
    w = World(paths, policy="keep").steps(3)
    assert w.read_times == [] and w.state["cap"] == "unwatched"
    w.set_policy("stop")
    w.steps(3)
    assert len(w.read_times) == 3 and w.state["cap"] == "attached"
    w.set_policy("keep")
    w.steps(3)
    assert len(w.read_times) == 3 and w.state["cap"] == "unwatched"


def test_switching_to_keep_resets_the_failed_count(paths):
    w = World(paths, default=False).steps(2)
    assert w.w.failed == 2
    w.set_policy("keep")
    w.step()
    w.set_policy("stop")
    w.steps(2)
    assert w.stops == [] and w.w.failed == 2


def test_state_file_written_only_on_change(paths, monkeypatch):
    writes = []
    real = cap.write_atomic
    monkeypatch.setattr(cap, "write_atomic", lambda *a, **k: (writes.append(a[0]), real(*a, **k)))
    World(paths).steps(50)
    assert len(writes) == 1
    writes.clear()
    World(paths, policy="keep").steps(50)
    assert len(writes) == 1


def test_hourly_line_carries_the_three_counts(paths):
    w = World(paths)
    w.script = [True, False, True, False, False, True, False, False, True]
    w.steps(3)                           # a look that answers; a miss recovered; a failed look
    assert not [l for l in w.lines if "last hour" in l]
    w.script, w.default = [], True
    while w.t < 1000.0 + 3600 + 10:
        w.step()
    lines = [l for l in w.lines if "last hour" in l]
    assert len(lines) == 1
    assert "1 misses recovered" in lines[0] and "1 failed looks" in lines[0]
    n = int(lines[0].split("hour ")[1].split(" looks")[0])
    assert 1700 <= n <= 1801             # about 3600 s / 2 s


def test_nothing_is_logged_unless_it_acts_or_the_hour_is_up(paths):
    w = World(paths).steps(100)
    assert w.lines == []


def test_the_package_does_not_name_the_clock_chip():
    bad = ("/sys/class/rtc", "1-0032", "hwclock")
    for sub in ("meshcore_node", "packaging"):
        for f in (ROOT / sub).rglob("*"):
            if f.is_file() and f.suffix != ".pyc":
                text = f.read_text(errors="ignore")
                for b in bad:
                    assert b not in text, "%s names %s" % (f, b)


# -- cap-lora-1262: the ID read and the writes survive the dead tenth ---------------

def load_script():
    path = str(ROOT / "packaging" / "cap-lora-1262")
    sys.path.insert(0, str(ROOT))
    loader = importlib.machinery.SourceFileLoader("cap_lora_script", path)
    spec = importlib.util.spec_from_loader("cap_lora_script", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class FakeExpander:
    """Fakes cap.read_id and the three register writes: ``id_script`` / ``write_script`` per attempt."""

    def __init__(self, id_script, write_script=()):
        self.ids, self.writes = list(id_script), list(write_script)
        self.id_calls = self.write_calls = 0

    def read_id(self):
        self.id_calls += 1
        if not (self.ids.pop(0) if self.ids else True):
            raise OSError(121, "Remote I/O error")
        return 0xA2

    def write_all(self):
        self.write_calls += 1
        if not (self.writes.pop(0) if self.writes else True):
            raise OSError(121, "Remote I/O error")


def wire(monkeypatch, script, fake, sleeps):
    monkeypatch.setattr(script.cap, "read_id", fake.read_id)
    monkeypatch.setattr(script.time, "sleep", sleeps.append)
    state = []
    monkeypatch.setattr(script, "led", lambda name, v: state.append((name, v)))
    monkeypatch.setattr(script, "read_led", lambda name: next(
        (v for n, v in reversed(state) if n == name), 0))
    monkeypatch.setattr(script, "record_5v", lambda on: None)
    # the three register writes as one group: replace the group's I/O with the fake
    real_open, real_ioctl, real_write, real_close = os.open, None, None, os.close
    monkeypatch.setattr(script.os, "open", lambda *a, **k: 99)
    monkeypatch.setattr(script.fcntl, "ioctl", lambda *a, **k: None)
    monkeypatch.setattr(script.os, "close", lambda fd: None)

    def fake_write(fd, data):
        if len(data) == 2 and data[0] == 0x05:         # first write of the group
            fake.write_all()
    monkeypatch.setattr(script.os, "write", fake_write)
    return state


def test_start_survives_one_failed_id_read(monkeypatch, tmp_path):
    script = load_script()
    fake, sleeps = FakeExpander([False, True]), []
    state = wire(monkeypatch, script, fake, sleeps)
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path))
    script.start()
    assert fake.id_calls == 2 and not (tmp_path / "no-cap").exists()
    assert ("ext_5v_out", 0) not in state and ("ext_5v_out", 1) in state
    assert sleeps == [0.3, 0.1, 0.3]                   # 5V read-back gap, the 0.1 s settle, one 0.3 s gap


def test_start_survives_one_failed_write_group(monkeypatch, tmp_path):
    script = load_script()
    fake, sleeps = FakeExpander([True], [False, True]), []
    state = wire(monkeypatch, script, fake, sleeps)
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path))
    script.start()
    assert fake.write_calls == 2 and not (tmp_path / "no-cap").exists()
    assert ("ext_5v_out", 0) not in state


def test_start_with_no_cap_tries_3_times_then_turns_the_5v_off_once(monkeypatch, tmp_path):
    script = load_script()
    fake, sleeps = FakeExpander([False, False, False]), []
    state = wire(monkeypatch, script, fake, sleeps)
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path))
    script.start()
    assert fake.id_calls == 3
    assert sleeps == [0.3, 0.1, 0.3, 0.3, 0.3, 0.3]    # on (read-back gap), settle, 2 ID gaps, two offs
    switch = [v for n, v in state if n == "ext_5v_out"]
    assert switch == [1, 0, 0]       # on once, then off (start() switches off once more as its safety net)
    assert (tmp_path / "no-cap").exists()


def test_on_and_check_use_the_same_retry(monkeypatch, tmp_path):
    script = load_script()
    fake, sleeps = FakeExpander([False, False, True]), []
    wire(monkeypatch, script, fake, sleeps)
    assert script.check_present(lambda s: sleeps.append(s)) is True and fake.id_calls == 3
    fake2 = FakeExpander([False, False, False])
    wire(monkeypatch, script, fake2, sleeps)
    assert script.check_present(lambda s: None) is False and fake2.id_calls == 3
    fake3 = FakeExpander([False, True])
    state = wire(monkeypatch, script, fake3, [])
    script.power_on()
    assert fake3.id_calls == 2 and ("ext_5v_out", 0) not in state


def test_cap_script_start_without_cap_leaves_marker_and_exits_0(tmp_path):
    """`cap-lora-1262 start` where there is no LED and no I2C bus (this test machine): the
    marker is left, exit 0; the start script then exits 3."""
    env = dict(os.environ, RUNTIME_DIRECTORY=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
    script = ROOT / "packaging" / "cap-lora-1262"
    tmp_script = tmp_path / "cap-lora-1262"
    tmp_script.write_text(script.read_text())
    (tmp_path / "meshcore_node").symlink_to(ROOT / "meshcore_node")
    p = subprocess.run([sys.executable, str(tmp_script), "start"], env=env, capture_output=True, text=True)
    assert p.returncode == 0 and (tmp_path / "no-cap").exists()
    assert "No Cap LoRa-1262" in p.stdout
    start = ROOT / "packaging" / "meshcore-node-start"
    p = subprocess.run(["sh", str(start)], env=env, capture_output=True, text=True)
    assert p.returncode == 3 and "No Cap LoRa-1262" in p.stderr
    c = subprocess.run([sys.executable, str(tmp_script), "check"], env=env, capture_output=True, text=True)
    assert c.returncode == 1 and c.stdout.strip() == "not found"


def test_tile_cap_colour_and_chip():
    pytest.importorskip("PIL")
    pytest.importorskip("numpy")
    from meshcore_node import tile
    assert tile.cap_colour("attached") == tile.GREEN
    for t in ("removed: node stopped", "missing", "not found at start",
              "Cap removed. Turns on when it is back.", "Another Cap is on. The node stays off.",
              "Cap is on. Take it off and seat it again."):
        assert tile.cap_colour(t) == tile.YELLOW
    for t in ("Not watched", "not checked", "not checked (5 V off)", "?"):
        assert tile.cap_colour(t) == tile.NEAR
    assert tile.cap_chip_on("attached") and tile.cap_chip_on("Not watched")
    assert not tile.cap_chip_on("not checked (5 V off)") and not tile.cap_chip_on("removed: node stopped")
    assert not tile.cap_chip_on("Cap removed. Turns on when it is back.")
    assert list(tile.CAP_NAMES) == ["restore", "stop", "keep"]
    assert tile.CAP_NAMES["restore"] == "Turn off, on again when back"
