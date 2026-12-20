"""The 5 V state comes from a file that cap-lora-1262 writes, never from the switch itself:
collect.cap() reads ext5v.json; the script records each write; nothing under meshcore_node/ names
the switch."""

import importlib.machinery
import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

from conftest import make_paths
from meshcore_node import collect

ROOT = Path(__file__).resolve().parent.parent
SWITCH = "ext_5v" + "_out"  # split so this file does not name the switch itself


def load_script():
    loader = importlib.machinery.SourceFileLoader("cap_lora_1262", str(ROOT / "packaging" / "cap-lora-1262"))
    spec = importlib.util.spec_from_loader("cap_lora_1262", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def script(tmp_path, monkeypatch):
    """The script with a fake LED directory, a fake run directory and a Cap that answers."""
    mod = load_script()
    leds = tmp_path / "leds"
    for name in (SWITCH, "ext_usb_gpio_fun"):
        (leds / name).mkdir(parents=True)
    monkeypatch.setattr(mod, "LEDS", str(leds) + "/%s/brightness")
    monkeypatch.setattr(mod, "RUN_DIR", str(tmp_path / "run" / "cz"))
    monkeypatch.setattr(mod, "expander_pin0_high", lambda: None)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    mod.leds = leds
    mod.state = tmp_path / "run" / "cz" / "ext5v.json"
    return mod


def switch_value(mod):
    return (mod.leds / SWITCH / "brightness").read_text()


# --- collect.cap() reads the file -------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    ('{"on": true, "at": 1}', {"power": True}),
    ('{"on": false, "at": 1}', {"power": False}),
    (None, {}),                       # absent: no power key
    ("not json{", {}),                # broken
    ('{"at": 1}', {}),                # no "on"
    ('{"on": 1, "at": 1}', {}),       # not a boolean
    ("[true]", {}),                   # wrong shape
])
def test_cap_reads_the_state_file(tmp_path, text, want):
    paths = make_paths(tmp_path)
    paths.run_dir.mkdir()
    if text is not None:
        paths.ext5v_state.write_text(text)
    assert collect.cap(paths) == want


def test_cap_merges_watcher_state_and_power(tmp_path):
    paths = make_paths(tmp_path)
    paths.run_dir.mkdir()
    paths.cap_state.write_text('{"cap": "attached", "at": 3}')
    paths.ext5v_state.write_text('{"on": true, "at": 1}')
    assert collect.cap(paths) == {"cap": "attached", "at": 3, "power": True}


def test_cap_never_opens_the_switch(tmp_path, monkeypatch):
    paths = make_paths(tmp_path)
    opened = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(str(self)), real(self, *a, **k))[1])
    collect.cap(paths)
    assert opened and not any(SWITCH in o or "/sys/class/leds" in o for o in opened)


def test_nothing_in_the_package_names_the_switch():
    hits = [str(f.relative_to(ROOT)) for f in (ROOT / "meshcore_node").rglob("*")
            if f.is_file() and f.suffix != ".pyc" and SWITCH in f.read_text(errors="replace")]
    assert hits == [], f"{hits} name the 5 V switch; only packaging/cap-lora-1262 may"


def test_paths_has_no_switch_path(tmp_path):
    assert not hasattr(make_paths(tmp_path), "ext_5v")


# --- the script records every write ------------------------------------------------------------

def test_off_records_false(script):
    script.main(["off"])
    assert switch_value(script) == "0"
    d = json.loads(script.state.read_text())
    assert d["on"] is False and isinstance(d["at"], int)


def test_on_records_true_and_makes_the_directory(script):
    assert not script.state.parent.exists()
    script.main(["on"])
    assert switch_value(script) == "1"
    assert json.loads(script.state.read_text())["on"] is True
    assert stat.S_IMODE(os.stat(script.state).st_mode) == 0o644
    assert stat.S_IMODE(os.stat(script.state.parent).st_mode) == 0o755
    assert not list(script.state.parent.glob("*.tmp"))


def test_start_records_true_then_off_records_false(script, monkeypatch, tmp_path):
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path / "rt"))
    script.main(["start"])
    assert switch_value(script) == "1" and json.loads(script.state.read_text())["on"] is True
    assert not (tmp_path / "rt" / "no-cap").exists()
    script.main(["off"])
    assert switch_value(script) == "0" and json.loads(script.state.read_text())["on"] is False


def test_start_without_cap_leaves_the_5v_off_and_recorded_off(script, monkeypatch, tmp_path):
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path / "rt"))

    def no_cap():
        raise OSError(121, "Remote I/O error")
    monkeypatch.setattr(script, "expander_pin0_high", no_cap)
    script.main(["start"])
    assert switch_value(script) == "0"
    assert json.loads(script.state.read_text())["on"] is False
    assert (tmp_path / "rt" / "no-cap").exists()


def test_a_failed_record_never_fails_the_switch(script, monkeypatch):
    monkeypatch.setattr(script, "RUN_DIR", "/proc/nonexistent/cz")  # cannot be made
    script.main(["on"])                      # no exception, no SystemExit
    assert switch_value(script) == "1"
    script.main(["off"])
    assert switch_value(script) == "0"


def test_a_failed_switch_write_raises_and_records_nothing(script, monkeypatch):
    monkeypatch.setattr(script, "LEDS", str(script.leds / "missing") + "/%s/brightness")
    with pytest.raises(OSError):
        script.switch_5v(True)
    assert not script.state.exists()


# --- the switch is read back (2026-12-20: the expander refused an `off`) ----------------------

class StuckSwitch:
    """A switch that ignores the first `misses` writes (the expander refusing them)."""
    def __init__(self, mod, misses):
        self.mod, self.misses, self.writes = mod, misses, 0
        self.path = mod.leds / SWITCH / "brightness"
        self.path.write_text("255")                 # on, as the device reads it

    def led(self, name, value):
        if name != SWITCH:
            return
        self.writes += 1
        if self.writes > self.misses:
            self.path.write_text("255" if value else "0")


def test_off_is_written_again_until_the_switch_reads_off(script, monkeypatch):
    sw = StuckSwitch(script, misses=2)
    sleeps = []
    monkeypatch.setattr(script, "led", sw.led)
    script.switch_5v(False, sleeps.append)
    assert sw.writes == 3 and sleeps == [0.3] * 5      # read-back gap each round, retry gap between
    assert switch_value(script) == "0" and json.loads(script.state.read_text())["on"] is False


def test_off_that_never_takes_exits_1_and_records_on(script, monkeypatch):
    sw = StuckSwitch(script, misses=99)
    monkeypatch.setattr(script, "led", sw.led)
    with pytest.raises(SystemExit) as e:
        script.main(["off"])
    assert "did not switch off" in str(e.value.code)
    assert sw.writes == script.SWITCH_TRIES == 10
    assert json.loads(script.state.read_text())["on"] is True      # the record says what it reads


def test_on_is_read_back_too(script, monkeypatch):
    sw = StuckSwitch(script, misses=1)
    sw.path.write_text("0")
    monkeypatch.setattr(script, "led", sw.led)
    script.switch_5v(True)
    assert sw.writes == 2 and switch_value(script) == "255"


def test_one_stale_read_back_is_not_trusted(script, monkeypatch):
    """A refused read returns the last number: the first read back says off, the second (the truth)
    says on, so the write is tried again."""
    sw = StuckSwitch(script, misses=1)
    reads = iter(["0", "255"])
    real = script.read_led
    monkeypatch.setattr(script, "led", sw.led)
    monkeypatch.setattr(script, "read_led", lambda n: int(next(reads)) if sw.writes == 1 else real(n))
    script.switch_5v(False)
    assert sw.writes == 2 and switch_value(script) == "0"

