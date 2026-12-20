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
mean the Cap is gone: with "Turn off and stay off" (the default) it stops the node, whose
ExecStopPost turns the 5 V off. With "Keep running" it does not read the bus at all. It records
what it sees in ``cap.json`` in the run directory, for the Status page, writing that file only
when the state changes. It never touches the clock chip: a failed read of that chip through its
driver writes a kernel line, a failed raw read of 0x43 writes none.
"""

import fcntl
import json
import math
import os
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Dict, Optional

from . import appsettings
from .atomic import write_atomic
from .config import NODE_UNIT, Paths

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
                 log: Callable[[str], None] = _log, alive: Callable[[], bool] = lambda: True) -> None:
        self.paths, self.probe, self.stop_node, self.now, self.sleep = paths, probe, stop_node, now, sleep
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
        if appsettings.load(self.paths)["cap_removed"] == "keep":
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
        self.stop_node()


def _stop_node() -> None:
    # --no-block: this unit is bound to the node and is stopped with it.
    subprocess.run(["systemctl", "stop", "--no-block", NODE_UNIT], check=False)


def watch(paths: Paths) -> int:
    running = {"on": True}

    def term(*_: Any) -> None:
        running["on"] = False
    signal.signal(signal.SIGTERM, term)
    w = Watcher(paths, read_id, _stop_node, alive=lambda: running["on"])
    while running["on"] and not w.done:
        w.wait_for_next_look()
        if running["on"]:
            w.step()
    return 0


def main(argv: "list[str]") -> int:
    if argv == ["check"]:
        ok = present()
        print("attached" if ok else "not found")
        return 0 if ok else 1
    if argv == ["watch"]:
        return watch(Paths())
    sys.stderr.write("usage: python3 -m meshcore_node.cap check|watch\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
