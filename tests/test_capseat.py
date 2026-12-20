"""The seat watcher (waits for the Cap to come back after the Cap watcher stopped the node) with a
fake header, fake systemd and a fake clock: it must first see the header empty (2 reads in a row),
then a Cap seated (3 in a row); only then does it release the lines and start the node, once for
each seating. And the Cap watcher starts it only under "on again when back"."""

import json
from pathlib import Path

import pytest

from conftest import make_paths
from meshcore_node import appsettings, cap, config

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def paths(tmp_path):
    return make_paths(tmp_path)


class Bench:
    """A Seat on a fake header. ``reads`` is the script of header readings, then ``default``."""

    def __init__(self, paths, reads=(), default="empty", policy="restore", node="inactive", accepts=True):
        st = appsettings.load(paths)
        st["cap_removed"] = policy
        appsettings.save(paths, st)
        self.paths, self.reads, self.default = paths, list(reads), default
        self.node, self.accepts = node, accepts
        self.starts, self.releases, self.lines, self.read_count, self.sleeps = 0, 0, [], 0, []
        self.t = 1000.0
        self.s = cap.Seat(paths, self.read, lambda: self.node, self.start, self.release,
                          now=lambda: self.t, sleep=self.sleep, log=self.lines.append)

    def read(self):
        self.read_count += 1
        return self.reads.pop(0) if self.reads else self.default

    def start(self):
        self.starts += 1
        if self.accepts:
            self.node = "active"           # the Cap LoRa-1262: the node comes up
        else:
            self.node = "failed"           # another Cap: the start step leaves no-cap, the unit fails
        return True

    def release(self):
        self.releases += 1

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s

    def steps(self, n):
        for _ in range(n):
            self.s.step()
            self.t += 1.0
        return self

    @property
    def state(self):
        return json.loads(self.paths.cap_state.read_text())


def test_empty_then_seated_starts_the_node_once(paths):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "seated"]).steps(5)
    assert b.starts == 1 and b.releases == 1
    assert b.s.done and b.node == "active"
    b.steps(5)                                   # done: nothing more
    assert b.starts == 1 and b.releases == 1


def test_release_comes_before_the_start(paths):
    order = []
    b = Bench(paths, ["empty", "empty", "seated", "seated", "seated"])
    b.s.release = lambda: order.append("release")
    b.s.start_node = lambda: order.append("start") or True
    b.steps(5)
    assert order == ["release", "start"]


def test_seated_without_empty_first_does_not_start(paths):
    b = Bench(paths, default="seated").steps(30)
    assert b.starts == 0 and not b.s.done
    assert b.state["cap"] == "waiting" and b.state["step"] == "off"


def test_one_empty_read_is_not_enough(paths):
    b = Bench(paths, ["empty", "seated", "seated", "seated", "seated"]).steps(5)
    assert b.starts == 0


def test_two_seated_reads_then_one_empty_does_not_start(paths):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "empty", "seated", "seated"], default="seated").steps(7)
    assert b.starts == 0 and b.state["step"] == "on"
    b.steps(1)                                   # a third in a row after the empty one
    assert b.starts == 1


def test_an_unclear_read_breaks_the_run(paths):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "unknown", "seated", "seated"]).steps(7)
    assert b.starts == 0


def test_waiting_state_for_the_tile(paths):
    b = Bench(paths, ["empty", "empty"]).steps(2)
    assert b.state["cap"] == "waiting" and b.state["step"] == "on"


def test_refused_start_goes_back_to_waiting_for_empty_and_does_not_try_again_while_seated(paths):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "seated"], accepts=False).steps(5)
    assert b.starts == 1 and not b.s.done
    assert b.state["cap"] == "other"
    b.default = "seated"
    b.steps(60)                                  # the other Cap stays seated: no second try
    assert b.starts == 1 and b.state["cap"] == "other"
    b.default = "empty"
    b.steps(2)
    assert b.state["cap"] == "waiting" and b.state["step"] == "on"
    b.default = "seated"
    b.accepts = True
    b.steps(3)                                   # the Cap LoRa-1262 is seated: one try, it works
    assert b.starts == 2 and b.s.done


def test_the_start_gets_a_settle_time_before_it_is_judged(paths):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "seated"]).steps(5)
    assert b.sleeps == [cap.SEAT_START_SETTLE_S]


def test_node_running_ends_it_without_touching_the_lines(paths):
    b = Bench(paths, node="active")
    b.s.phase = "off"                            # past the stopping phase
    b.steps(3)
    assert b.s.done and b.read_count == 0 and b.starts == 0 and b.releases == 0


def test_it_waits_while_the_node_is_still_stopping(paths):
    b = Bench(paths, node="deactivating")
    b.steps(5)
    assert b.read_count == 0 and not b.s.done
    b.node = "inactive"
    b.steps(1)
    assert b.read_count == 1


def test_it_gives_up_when_the_node_never_stops(paths):
    b = Bench(paths, node="active").steps(int(cap.SEAT_STOP_WAIT_S) + 1)
    assert b.s.done and b.read_count == 0


@pytest.mark.parametrize("policy", ["stop", "keep"])
def test_a_setting_other_than_restore_ends_it_at_once(paths, policy):
    b = Bench(paths, ["empty", "empty", "seated", "seated", "seated"], policy=policy).steps(5)
    assert b.s.done and b.s.cleanup
    assert b.read_count == 0 and b.starts == 0


def test_the_setting_changing_away_ends_it_midway(paths):
    b = Bench(paths, ["empty", "empty", "seated"]).steps(3)
    st = appsettings.load(paths)
    st["cap_removed"] = "stop"
    appsettings.save(paths, st)
    b.default = "seated"
    b.steps(5)
    assert b.s.done and b.starts == 0
    assert b.state["cap"] == "missing"


def test_one_log_line_for_each_change_of_state_and_nothing_periodic(paths):
    b = Bench(paths, ["seated", "seated", "seated", "empty", "empty"]).steps(5)
    assert len(b.lines) == 2                     # seated (wait for empty), then empty (wait for a Cap)
    b.default = "empty"
    b.steps(100)
    assert len(b.lines) == 2


# -- reading the pins ---------------------------------------------------------------------------

def test_seat_lines_come_from_the_node_settings(paths):
    paths.node_conf.write_text("gpio_chip = /dev/gpiochip0\nlora_dio_1 = 23\nlora_busy = 22\n")
    assert cap.seat_lines(paths) == ("/dev/gpiochip0", 22, 23)


@pytest.mark.parametrize("conf", [
    "lora_busy = 22\n",                                          # DIO1 missing
    "lora_busy = x\nlora_dio_1 = 23\n",
    "lora_busy = 9\nlora_dio_1 = 23\n",                          # an SPI pin: never requested
    "lora_busy = 22\nlora_dio_1 = 22\n",
    "gpio_chip = /etc/passwd\nlora_busy = 22\nlora_dio_1 = 23\n",
])
def test_unusable_pins_are_refused(paths, conf):
    paths.node_conf.write_text(conf)
    assert cap.seat_lines(paths) is None


def _fake_gpioget(monkeypatch, stdout, rc=0):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return type("P", (), {"returncode": rc, "stdout": stdout})()
    monkeypatch.setattr(cap.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("out,want", [
    # the device's real output with --numeric (gpioget 2.2.1, measured 2026-12-20): values only
    ("1 1\n", "empty"), ("0 0\n", "seated"), ("0 1\n", "unknown"), ("1\n", "unknown"),
    ("1 1 1\n", "unknown"), ('"22"=1 "23"=1\n', "unknown"), ("", "unknown"),
])
def test_read_header(monkeypatch, out, want):
    calls = _fake_gpioget(monkeypatch, out)
    assert cap.read_header("/dev/gpiochip0", 22, 23) == want
    argv = calls[0]
    assert argv[0] == "gpioget" and argv[argv.index("--bias") + 1] == "pull-up"
    assert [a for a in argv if a.isdigit()] == ["22", "23"]        # no other line is requested


def test_read_header_failure_is_unknown(monkeypatch):
    _fake_gpioget(monkeypatch, "1 1\n", rc=1)
    assert cap.read_header("/dev/gpiochip0", 22, 23) == "unknown"


def test_release_requests_the_two_lines_with_the_bias_off(monkeypatch):
    calls = _fake_gpioget(monkeypatch, "1 1\n")
    cap.release_lines("/dev/gpiochip0", 22, 23)
    argv = calls[0]
    assert argv[argv.index("--bias") + 1] == "disabled" and [a for a in argv if a.isdigit()] == ["22", "23"]


def test_the_seat_code_never_names_the_spi_pins_or_i2c():
    src = (ROOT / "meshcore_node" / "cap.py").read_text()
    seat_src = src[src.index("# -- the seat watcher"):src.index("def main")]
    assert "I2C_BUS" not in seat_src and "read_id" not in seat_src and "present(" not in seat_src
    assert "SPI_PINS" in seat_src


# -- the Cap watcher hands over to it ------------------------------------------------------------

def _three_failed_looks(paths, policy):
    st = appsettings.load(paths)
    st["cap_removed"] = policy
    appsettings.save(paths, st)
    order = []
    t = {"t": 1000.0}

    def sleep(s):
        t["t"] += s

    def probe():
        raise OSError(121, "gone")
    w = cap.Watcher(paths, probe, lambda: order.append("stop"), now=lambda: t["t"], sleep=sleep,
                    log=lambda _: None, start_seat=lambda: order.append("seat"))
    for _ in range(3):
        w.step()
        t["t"] += 2
    return order


def test_restore_starts_the_seat_watcher_then_stops_the_node(paths):
    assert _three_failed_looks(paths, "restore") == ["seat", "stop"]


def test_stop_never_starts_the_seat_watcher(paths):
    assert _three_failed_looks(paths, "stop") == ["stop"]


def test_keep_never_starts_the_seat_watcher_or_stops_the_node(paths):
    assert _three_failed_looks(paths, "keep") == []


# -- the setting ---------------------------------------------------------------------------------

def test_a_fresh_settings_file_is_restore(paths):
    assert appsettings.load(paths)["cap_removed"] == "restore"
    assert config.DEFAULT_CAP_POLICY == "restore" and config.CAP_POLICIES == ("restore", "stop", "keep")


@pytest.mark.parametrize("stored", ["stop", "keep", "restore"])
def test_an_existing_settings_file_keeps_its_value(paths, stored):
    paths.state_dir.mkdir()
    paths.settings.write_text(json.dumps({"cap_removed": stored}))
    assert appsettings.load(paths)["cap_removed"] == stored


def test_the_unit_is_not_started_by_anything_else():
    unit = (ROOT / "packaging/systemd/cardputerzero-meshcore-capseat.service").read_text()
    assert "[Install]" not in unit and "WantedBy" not in unit
    for other in (ROOT / "packaging/systemd").glob("*.service"):
        if other.name != "cardputerzero-meshcore-capseat.service":
            assert "capseat" not in other.read_text()
    assert "meshcore_node.cap seat" in unit
    assert "i2c" not in unit.lower().replace("no i2c", "")


def test_status_texts_for_the_waiting_states(env):
    actions, paths, runner, _ = env
    from test_helper import show
    runner.replies[("systemctl", "show", "meshcore-node.service")] = show(active="inactive")
    paths.run_dir.mkdir()
    for blob, want in ((json.dumps({"cap": "waiting", "step": "on"}), "Cap removed. Turns on when it is back."),
                       (json.dumps({"cap": "waiting", "step": "off"}), "Cap is on. Take it off and seat it again."),
                       (json.dumps({"cap": "other"}), "Another Cap is on. The node stays off.")):
        paths.cap_state.write_text(blob)
        assert actions.call("status", {})["cap"] == want
    runner.replies[("systemctl", "show", "meshcore-node.service")] = show()      # running: stale file ignored
    assert actions.call("status", {})["cap"] != "Cap removed. Turns on when it is back."
