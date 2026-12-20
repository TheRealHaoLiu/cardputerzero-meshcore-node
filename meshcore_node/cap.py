"""The Cap LoRa-1262: is it on the header, and the watcher that acts when it goes.

The Cap is found by reading the ID register of its I/O expander (PI4IOE5V6408 at 0x43 on
I2C-1). That read changes nothing. It only answers while the EXT 5 V is on (probed 2026-12-18:
no answer with the Cap seated and the 5 V off), so the Cap cannot be looked for with the node off.

The dead tenth of a second: on this device the expander (0x43) and the clock chip (0x32) refuse
every transfer for about 85 ms at the start of each wall-clock second, and answer normally
otherwise; so any single read has about a 1 in 10 chance of failing. The watcher
(``python3 -m meshcore_node.cap watch``, cardputerzero-meshcore-capwatch.service, bound to
meshcore-node.service) therefore reads only the expander, once every 2 s in the middle of the
second (at 2k + 0.5 s on the wall clock), and after a miss reads again 0.3 s later, which cannot
fall in the same window. Two misses make one failed look; three failed looks in a row (about 6 s)
mean the Cap is gone: with "Turn off, on again when back" (the default) or "Turn off and stay
off" it stops the node, whose ExecStopPost turns the 5 V off. With "Keep running" it does not read
the bus at all. It records what it sees in ``cap.json`` in the run directory, for the Status page,
writing that file only when the state changes. It never touches the clock chip: a failed read of
that chip through its driver writes a kernel line, a failed raw read of 0x43 writes none.

The seat watcher (``python3 -m meshcore_node.cap seat``, cardputerzero-meshcore-capseat.service)
runs only after the Cap watcher stopped the node under "on again when back". With the node off and
the 5 V off the expander is silent, so it reads the radio's BUSY and DIO1 lines instead (numbers
and chip from /etc/meshcore/meshcore.conf) with a weak pull-up, once a second: a seated Cap pulls
both low, an empty header leaves both high (measured 2026-12-20; the two Caps cannot be told apart
this way). No I2C, so the dead tenth does not matter, and no other pin: requesting GPIO 9 takes it
out of SPI. It must first see the header empty (2 reads in a row), then a Cap seated (3 in a row);
only then does it release the lines and start the node, whose own start step turns the 5 V on and
checks the ID. A Cap that stays seated after a fault is therefore never powered again and again,
and a refused Cap (not the Cap LoRa-1262) gets one try for each seating.
"""

import fcntl
import json
import math
import os
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Dict, Optional, Tuple

from . import appsettings
from .atomic import write_atomic
from . import confile
from .config import CAPSEAT_UNIT, NODE_UNIT, Paths

I2C_BUS = "/dev/i2c-1"
EXPANDER = 0x43
I2C_SLAVE = 0x0703
ID_REGISTER = 0x01
GRID_S = 2.0                   # one look every 2 s ...
GRID_OFFSET_S = 0.5            # ... at 2k + 0.5 s on the wall clock, far from the dead tenth
RECHECK_S = 0.3                # a miss is read once more this much later
FAILED_LOOKS_TO_ACT = 3        # in a row: about 6 s
SLICE_S = 0.2                  # sleeps are cut into pieces this long so SIGTERM is answered at once
REPORT_EVERY_S = 3600.0
SEAT_EMPTY_READS = 2           # the header must read empty this often in a row ...
SEAT_SEATED_READS = 3          # ... then seated this often in a row, before the node is started
SEAT_PERIOD_S = 1.0
SEAT_STOP_WAIT_S = 60.0        # how long to wait for the node to finish stopping
SEAT_START_SETTLE_S = 3.0      # after `systemctl start`, how long before judging the node
SPI_PINS = (7, 8, 9, 10, 11)   # never requested: a request takes the pin out of its SPI function


def read_id(bus: str = I2C_BUS) -> int:
    """The expander's ID register; OSError when nothing answers."""
    fd = os.open(bus, os.O_RDWR)
    try:
        fcntl.ioctl(fd, I2C_SLAVE, EXPANDER)
        os.write(fd, bytes([ID_REGISTER]))
        return os.read(fd, 1)[0]
    finally:
        os.close(fd)


def present(probe: Callable[[], int] = read_id) -> bool:
    """True when a PI4IOE5V6408 answers (manufacturer bits 0b101)."""
    try:
        return probe() >> 5 == 0b101
    except OSError:
        return False


def _log(line: str) -> None:
    print(line, flush=True)


def next_look(now: float) -> float:
    """The next time on the 2k + 0.5 s grid strictly after ``now`` (so at most 2 s ahead)."""
    return (math.floor((now - GRID_OFFSET_S) / GRID_S) + 1) * GRID_S + GRID_OFFSET_S


class Watcher:
    """The watcher's logic, apart from the clock and the bus so tests can drive it.

    ``sleep`` and ``now`` are injected; ``alive`` turns False when the process is told to stop."""

    def __init__(self, paths: Paths, probe: Callable[[], int], stop_node: Callable[[], None],
                 now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = _log, alive: Callable[[], bool] = lambda: True,
                 start_seat: Callable[[], None] = lambda: None) -> None:
        self.paths, self.probe, self.stop_node, self.now, self.sleep = paths, probe, stop_node, now, sleep
        self.start_seat = start_seat
        self.log, self.alive = log, alive
        self.failed = 0                       # failed looks in a row
        self.state: Optional[Dict[str, Any]] = None
        self.done = False
        self.polling = False
        self.looks = self.recovered = self.failed_total = 0
        self.report_from: Optional[float] = None

    def _record(self, state: Dict[str, Any]) -> None:
        if self.state is None or {k: v for k, v in state.items() if k != "at"} != \
                {k: v for k, v in self.state.items() if k != "at"}:
            self.state = state
            write_atomic(self.paths.cap_state, json.dumps(state) + "\n", 0o644)

    def _sleep(self, seconds: float) -> None:
        """Sleep in pieces of at most SLICE_S; stop early when told to."""
        end = self.now() + seconds
        left = seconds
        while left > 1e-9 and self.alive():
            self.sleep(min(SLICE_S, left))
            left = end - self.now()

    def wait_for_next_look(self) -> None:
        """Sleep to the next slot, computed from the wall clock each time round."""
        target = next_look(self.now())
        while self.alive():
            left = target - self.now()
            if left <= 0:
                return
            if left > GRID_S:                 # the clock was stepped back: aim again
                target = next_look(self.now())
                continue
            self.sleep(min(SLICE_S, left))

    def _report(self) -> None:
        if self.report_from is None:
            self.report_from = self.now()
        elif self.now() - self.report_from >= REPORT_EVERY_S:
            self.log("cap watch: in the last hour %d looks, %d misses recovered by the recheck, %d failed looks"
                     % (self.looks, self.recovered, self.failed_total))
            self.looks = self.recovered = self.failed_total = 0
            self.report_from = self.now()

    def step(self) -> None:
        """One round: read the setting; under Keep running do nothing on the bus, otherwise look."""
        if self.done:
            return
        policy = appsettings.load(self.paths)["cap_removed"]
        if policy == "keep":
            self.polling = False
            self.failed = 0
            self.report_from = None
            self.looks = self.recovered = self.failed_total = 0
            self._record({"cap": "unwatched", "at": self.now()})
            return
        self.polling = True
        self._report()
        self.looks += 1
        if present(self.probe):
            self.failed = 0
            self._record({"cap": "attached", "at": self.now()})
            return
        self._sleep(RECHECK_S)
        if present(self.probe):
            self.recovered += 1
            self.failed = 0
            self._record({"cap": "attached", "at": self.now()})
            return
        self.failed_total += 1
        self.failed += 1
        if self.failed < FAILED_LOOKS_TO_ACT:
            return
        self._record({"cap": "missing", "action": "stopped the node", "at": self.now()})
        self.log("cap watch: the Cap did not answer %d looks in a row; stopping the node" % self.failed)
        self.done = True
        if policy == "restore":
            self.start_seat()             # first: the stop below also ends this unit
        self.stop_node()


def _start_seat() -> None:
    subprocess.run(["systemctl", "start", "--no-block", CAPSEAT_UNIT], check=False)


def _stop_node() -> None:
    # --no-block: this unit is bound to the node and is stopped with it.
    subprocess.run(["systemctl", "stop", "--no-block", NODE_UNIT], check=False)


def watch(paths: Paths) -> int:
    running = {"on": True}

    def term(*_: Any) -> None:
        running["on"] = False
    signal.signal(signal.SIGTERM, term)
    w = Watcher(paths, read_id, _stop_node, alive=lambda: running["on"], start_seat=_start_seat)
    while running["on"] and not w.done:
        w.wait_for_next_look()
        if running["on"]:
            w.step()
    return 0


# -- the seat watcher ----------------------------------------------------------------------

def seat_lines(paths: Paths) -> Optional[Tuple[str, int, int]]:
    """(chip, BUSY line, DIO1 line) from the node's settings, or None when they are not usable
    (missing, not numbers, or a line that is an SPI pin)."""
    conf = confile.read(paths.node_conf)
    chip = conf.get("gpio_chip", "/dev/gpiochip0")
    try:
        busy, dio = int(conf["lora_busy"]), int(conf["lora_dio_1"])
    except (KeyError, ValueError):
        return None
    if not chip.startswith("/dev/gpiochip") or not chip[len("/dev/gpiochip"):].isdigit():
        return None
    if busy == dio or any(n < 0 or n > 27 or n in SPI_PINS for n in (busy, dio)):
        return None
    return chip, busy, dio


def _gpioget(chip: str, lines: "list[int]", bias: str) -> Optional[Dict[int, int]]:
    argv = ["gpioget", "--chip", chip, "--bias", bias, "--hold-period", "30ms", "--numeric",
            *[str(n) for n in lines]]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    # With --numeric, gpioget (libgpiod 2.2.1 on the device) prints only the values, in the order
    # the lines were asked for: "0 0". Measured 2026-12-20; the "22"=1 form is without --numeric.
    vals = p.stdout.split()
    if len(vals) != len(lines) or any(v not in ("0", "1") for v in vals):
        return None
    return {n: int(v) for n, v in zip(lines, vals)}


def read_header(chip: str, busy: int, dio: int) -> str:
    """"empty" (both lines high against the pull-up), "seated" (both low) or "unknown"."""
    got = _gpioget(chip, [busy, dio], "pull-up")
    if got is None:
        return "unknown"
    if got[busy] == 1 and got[dio] == 1:
        return "empty"
    if got[busy] == 0 and got[dio] == 0:
        return "seated"
    return "unknown"


def release_lines(chip: str, busy: int, dio: int) -> None:
    """Request the two lines once with the bias off, so no pull-up is left on them for the node."""
    _gpioget(chip, [busy, dio], "disabled")


def _node_state() -> str:
    p = subprocess.run(["systemctl", "is-active", NODE_UNIT], capture_output=True, text=True)
    return p.stdout.strip() or "unknown"


def _start_node() -> bool:
    return subprocess.run(["systemctl", "start", NODE_UNIT], check=False).returncode == 0


class Seat:
    """The seat watcher's logic, apart from the pins, systemd and the clock so tests can drive it.

    Phases: ``stopping`` (the node is still going down), ``off`` (a Cap is seated or the header is
    unclear: wait for it to read empty), ``on`` (the header is empty: wait for a Cap)."""

    def __init__(self, paths: Paths, read: Callable[[], str], node_state: Callable[[], str],
                 start_node: Callable[[], bool], release: Callable[[], None],
                 now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = _log) -> None:
        self.paths, self.read, self.node_state, self.start_node, self.release = \
            paths, read, node_state, start_node, release
        self.now, self.sleep, self.log = now, sleep, log
        self.phase = "stopping"
        self.empty = self.seated = 0
        self.waited = 0.0
        self.done = False
        self.cleanup = False                # True: ended by the setting, the node still off
        self.state: Optional[Dict[str, Any]] = None

    def _record(self, state: Dict[str, Any], line: str) -> None:
        if self.state is None or {k: v for k, v in state.items() if k != "at"} != \
                {k: v for k, v in self.state.items() if k != "at"}:
            self.state = state
            write_atomic(self.paths.cap_state, json.dumps(state) + "\n", 0o644)
            self.log("cap seat: " + line)

    def _end(self, line: str) -> None:
        self.done = True
        self.log("cap seat: " + line)

    def step(self) -> None:
        """One round, once a second."""
        if self.done:
            return
        if appsettings.load(self.paths)["cap_removed"] != "restore":
            self.done = self.cleanup = True
            self._record({"cap": "missing", "action": "stopped the node", "at": self.now()},
                         "the setting is no longer 'on again when back'; ending")
            return
        node = self.node_state()
        if self.phase == "stopping":
            if node in ("active", "activating", "reloading", "deactivating"):
                self.waited += SEAT_PERIOD_S
                if self.waited >= SEAT_STOP_WAIT_S:
                    self._end("the node did not stop; ending")
                return
            self.phase = "off"
        elif node in ("active", "activating", "reloading"):
            self._end("the node is running; ending")      # turned on by hand: leave the lines alone
            return
        what = self.read()
        if what == "empty":
            self.empty += 1
            self.seated = 0
        elif what == "seated":
            self.seated += 1
            self.empty = 0
        else:
            self.empty = self.seated = 0
        if self.phase == "off":
            if self.empty >= SEAT_EMPTY_READS:
                self.phase = "on"
                self.empty = self.seated = 0
                self._record({"cap": "waiting", "step": "on", "at": self.now()},
                             "the header is empty; waiting for a Cap")
            elif what == "seated" and (self.state or {}).get("cap") != "other":
                self._record({"cap": "waiting", "step": "off", "at": self.now()},
                             "a Cap is seated; waiting for the header to be empty")
            return
        if self.seated >= SEAT_SEATED_READS:
            self.log("cap seat: a Cap is seated; starting the node")
            self.release()
            ok = self.start_node()
            self.sleep(SEAT_START_SETTLE_S)
            if ok and self.node_state() == "active":
                self._end("the node is running; ending")
                return
            self.phase = "off"
            self.empty = self.seated = 0
            self._record({"cap": "other", "at": self.now()},
                         "the node did not start (not the Cap LoRa-1262?); waiting for the header to be empty")


def seat(paths: Paths) -> int:
    running = {"on": True}

    def term(*_: Any) -> None:
        running["on"] = False
    signal.signal(signal.SIGTERM, term)
    lines = seat_lines(paths)
    if lines is None:
        _log("cap seat: the radio's BUSY and DIO1 lines are not usable in the node's settings; ending")
        return 1
    chip, busy, dio = lines
    s = Seat(paths, lambda: read_header(chip, busy, dio), _node_state, _start_node,
             lambda: release_lines(chip, busy, dio))
    while running["on"] and not s.done:
        s.step()
        t_end = time.monotonic() + SEAT_PERIOD_S
        while running["on"] and not s.done and time.monotonic() < t_end:
            time.sleep(min(SLICE_S, max(0.0, t_end - time.monotonic())))
    # Ended by the setting, or told to stop, with the node still off: leave no pull-up on the lines.
    if (s.cleanup or not s.done) and s.phase != "stopping" and _node_state() not in (
            "active", "activating", "reloading"):
        release_lines(chip, busy, dio)
    return 0


def main(argv: "list[str]") -> int:
    if argv == ["check"]:
        ok = present()
        print("attached" if ok else "not found")
        return 0 if ok else 1
    if argv == ["watch"]:
        return watch(Paths())
    if argv == ["seat"]:
        return seat(Paths())
    sys.stderr.write("usage: python3 -m meshcore_node.cap check|watch|seat\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
