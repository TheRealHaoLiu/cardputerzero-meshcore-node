"""The Cap watcher with a fake I2C device: one miss is ignored, three in a row act, Keep running
does nothing but record, and the state file is written only when the state changes."""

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


def run(paths, script, policy="stop"):
    st = appsettings.load(paths)
    st["cap_removed"] = policy
    appsettings.save(paths, st)
    stops = []
    w = cap.Watcher(paths, FakeBus(script), lambda: stops.append(1), now=lambda: 5.0)
    for _ in script:
        w.step()
    return w, stops


def test_present_reads_the_id():
    assert cap.present(lambda: 0xA2) is True
    assert cap.present(lambda: 0x00) is False   # another chip at 0x43
    assert cap.present(FakeBus([False])) is False


def test_one_miss_is_ignored(paths):
    w, stops = run(paths, [True, False, True, False, False, True])
    assert stops == [] and json.loads(paths.cap_state.read_text())["cap"] == "attached"


def test_three_misses_stop_the_node(paths):
    w, stops = run(paths, [True, False, False, False, True, True])
    assert stops == [1] and w.done
    st = json.loads(paths.cap_state.read_text())
    assert st["cap"] == "missing" and st["action"] == "stopped the node"


def test_keep_running_only_records(paths):
    w, stops = run(paths, [True, False, False, False, False, False, True], policy="keep")
    assert stops == [] and not w.done
    assert json.loads(paths.cap_state.read_text())["cap"] == "attached"  # it came back
    w, stops = run(paths, [False, False, False, False], policy="keep")
    st = json.loads(paths.cap_state.read_text())
    assert stops == [] and st == {"cap": "missing", "action": "kept running", "at": 5.0}


def test_state_file_written_only_on_change(paths, monkeypatch):
    writes = []
    real = cap.write_atomic
    monkeypatch.setattr(cap, "write_atomic", lambda *a, **k: (writes.append(a[0]), real(*a, **k)))
    run(paths, [True] * 50)
    assert len(writes) == 1


def test_policy_change_is_read_when_acting(paths):
    st = appsettings.load(paths)
    st["cap_removed"] = "keep"
    appsettings.save(paths, st)
    stops = []
    w = cap.Watcher(paths, FakeBus([False] * 6), lambda: stops.append(1))
    w.step(); w.step(); w.step()
    assert stops == []
    st["cap_removed"] = "stop"
    appsettings.save(paths, st)
    w.step()
    assert stops == [1]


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
