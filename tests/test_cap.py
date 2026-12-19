"""The Cap watcher with a fake I2C device and a fake clock chip on the same bus: one miss is
ignored; five in a row with the clock chip answering act; a silent clock chip means the bus is out,
which is not a miss; Keep running does nothing but record; the state file is written only when the
state changes; with no clock chip on the machine it acts on 30 misses."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import make_paths
from meshcore_node import appsettings, cap

ROOT = Path(__file__).resolve().parent.parent


class FakeBus:
    """The expander's ID register: 0xA2 (manufacturer bits 101) while seated, else no answer."""

    def __init__(self, script):
        self.script = list(script)  # True: answers, False: no answer
        self.reads = 0

    def __call__(self):
        self.reads += 1
        ok = self.script.pop(0) if self.script else True
        if not ok:
            raise OSError(121, "Remote I/O error")
        return 0xA2


@pytest.fixture
def paths(tmp_path):
    return make_paths(tmp_path)


class Look:
    """One look at the bus: what the Cap does, and what the clock chip does (read only after a miss)."""
    def __init__(self, cap_ok, ref_ok=True):
        self.cap_ok, self.ref_ok = cap_ok, ref_ok


class World:
    """Drives a Watcher through a script of Looks and counts how often each chip was read."""
    def __init__(self, paths, policy="stop", with_reference=True):
        st = appsettings.load(paths)
        st["cap_removed"] = policy
        appsettings.save(paths, st)
        self.paths, self.stops, self.lines, self.ref_reads, self.cap_reads = paths, [], [], 0, 0
        self.t = 100.0
        self.cur = Look(True)
        self.w = cap.Watcher(paths, self.probe, lambda: self.stops.append(1), now=lambda: self.t,
                             reference=self.ref if with_reference else None, log=self.lines.append)

    def probe(self):
        self.cap_reads += 1
        if not self.cur.cap_ok:
            raise OSError(121, "Remote I/O error")
        return 0xA2

    def ref(self):
        self.ref_reads += 1
        if not self.cur.ref_ok:
            raise OSError(5, "Input/output error")
        return "12:00:00\n"

    def look(self, cap_ok, ref_ok=True):
        self.cur = Look(cap_ok, ref_ok)
        self.w.step()
        self.t += 2.0

    def run(self, cap_script, ref_ok=True):
        for c in cap_script:
            self.look(c, ref_ok)
        return self

    @property
    def state(self):
        return json.loads(self.paths.cap_state.read_text())


def test_present_reads_the_id():
    assert cap.present(lambda: 0xA2) is True
    assert cap.present(lambda: 0x00) is False   # another chip at 0x43
    assert cap.present(lambda: (_ for _ in ()).throw(OSError(121, "Remote I/O error"))) is False


def test_one_miss_is_ignored(paths):
    w = World(paths).run([True, False, True, False, False, True])
    assert w.stops == [] and w.state["cap"] == "attached"


def test_four_misses_then_an_answer_do_nothing(paths):
    w = World(paths).run([True, False, False, False, False, True, True])
    assert w.stops == [] and not w.w.done and w.state["cap"] == "attached"
    # and the count started over: four more misses still do nothing
    w.run([False] * 4)
    assert w.stops == []


def test_five_misses_with_the_clock_alive_stop_the_node_once(paths):
    w = World(paths).run([True] + [False] * 5)
    assert w.stops == [1] and w.w.done
    assert w.state["cap"] == "missing" and w.state["action"] == "stopped the node"
    w.run([False] * 10)             # done: nothing more happens
    assert w.stops == [1]


def test_sixty_looks_with_both_silent_never_stop(paths):
    w = World(paths).run([True])
    w.run([False] * 60, ref_ok=False)
    assert w.stops == [] and not w.w.done
    assert w.state["cap"] == "attached"
    starts = [l for l in w.lines if "not answering" in l]
    assert len(starts) == 1 and not [l for l in w.lines if "answers again" in l]
    w.look(True)                    # the bus is back
    ends = [l for l in w.lines if "answers again" in l]
    assert len(ends) == 1 and "120 s" in ends[0]
    assert w.state["cap"] == "attached"


def test_outage_ends_when_the_clock_answers_even_if_the_cap_does_not(paths):
    w = World(paths).run([True])
    w.run([False] * 3, ref_ok=False)
    w.run([False] * 4)              # clock back, Cap silent: four misses, not enough
    assert w.stops == []
    assert len([l for l in w.lines if "answers again" in l]) == 1
    w.look(False)                   # the fifth miss
    assert w.stops == [1]


def test_clock_silence_in_the_middle_of_a_run_restarts_the_count(paths):
    w = World(paths).run([True])
    w.run([False] * 4)
    w.look(False, ref_ok=False)     # bus out: count back to zero
    w.run([False] * 4)
    assert w.stops == []
    w.look(False)
    assert w.stops == [1]


def test_the_clock_is_read_only_after_a_miss(paths):
    w = World(paths).run([True] * 20)
    assert w.ref_reads == 0 and w.cap_reads == 20
    w.run([False] * 2)
    assert w.ref_reads == 2


def test_keep_running_records_and_does_not_stop(paths):
    w = World(paths, policy="keep").run([True] + [False] * 5)
    assert w.stops == [] and not w.w.done
    assert w.state == {"cap": "missing", "action": "kept running", "at": w.state["at"]}
    w.run([False] * 5)
    assert w.stops == []
    w.look(True)                    # it came back
    assert w.state["cap"] == "attached"


def test_no_reference_acts_on_thirty_misses_alone(paths):
    w = World(paths, with_reference=False).run([True] + [False] * 29)
    assert w.stops == [] and w.state["cap"] == "attached" and w.ref_reads == 0
    w.look(False)
    assert w.stops == [1]


def test_an_answer_resets_the_count_with_no_reference(paths):
    w = World(paths, with_reference=False).run([True] + [False] * 29)
    w.look(True)
    w.run([False] * 29)
    assert w.stops == []


def test_state_file_written_only_on_change(paths, monkeypatch):
    writes = []
    real = cap.write_atomic
    monkeypatch.setattr(cap, "write_atomic", lambda *a, **k: (writes.append(a[0]), real(*a, **k)))
    World(paths).run([True] * 50)
    assert len(writes) == 1
    # a whole outage in the middle writes nothing either
    writes.clear()
    w = World(paths).run([True] * 3)
    n = len(writes)
    w.run([False] * 20, ref_ok=False)
    w.run([True] * 3)
    assert len(writes) == n


def test_policy_change_is_read_when_acting(paths):
    w = World(paths, policy="keep")
    w.run([False] * 5)
    assert w.stops == []
    st = appsettings.load(paths)
    st["cap_removed"] = "stop"
    appsettings.save(paths, st)
    w.look(False)
    assert w.stops == [1]


def test_find_reference(tmp_path):
    assert cap.find_reference(str(tmp_path / "rtc" / "rtc*" / "time")) is None
    (tmp_path / "rtc" / "rtc0").mkdir(parents=True)
    (tmp_path / "rtc" / "rtc0" / "time").write_text("12:00:00\n")
    found = cap.find_reference(str(tmp_path / "rtc" / "rtc*" / "time"))
    assert found and found.endswith("rtc0/time") and cap.read_reference(found) == "12:00:00\n"
    with pytest.raises(OSError):
        cap.read_reference(str(tmp_path / "gone"))


def test_the_watcher_names_the_clock_chip_it_reads():
    assert "1-0032" in cap.REFERENCE_GLOB and cap.MISSES_TO_ACT == 5 and cap.MISSES_TO_ACT_ALONE == 30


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
