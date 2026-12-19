"""The Cap LoRa-1262: is it on the header, and the watcher that acts when it goes.

The Cap is found by reading the ID register of its I/O expander (PI4IOE5V6408 at 0x43 on
I2C-1). That read changes nothing. It only answers while the EXT 5 V is on (probed 2026-12-18:
no answer with the Cap seated and the 5 V off), so the Cap cannot be looked for with the node off.

The watcher (``python3 -m meshcore_node.cap watch``, cardputerzero-meshcore-capwatch.service,
bound to meshcore-node.service) reads it every 2 s while the node runs. A miss alone proves
nothing: the whole bus has gone silent for 6 s to 81 s with the Cap seated. So after a miss it
reads a second chip on the same bus, the real-time clock (RX8130 at 0x32, through its driver's
``time`` file). If the clock is silent too, the bus is not answering: that is not a miss, the count
restarts, and the journal gets a line when the outage starts and one when it ends. If the clock
answers, it is a miss; five misses in a row (about 10 seconds) mean the Cap is gone. Then, with
the setting "Turn off and stay off" (the default) it stops the node, whose ExecStopPost turns the 5 V
off; with "Keep running" it only records that the Cap is missing. With no clock on the machine it
acts on 30 misses in a row (about 60 seconds). Either way it records what it saw in ``cap.json``
in the run directory, for the Status page, and writes that file only when the state changes.
"""

import fcntl
import glob
import json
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
EVERY_S = 2.0
MISSES_TO_ACT = 5              # with the reference answering: 10 s
MISSES_TO_ACT_ALONE = 30       # no reference on this machine: 60 s
REFERENCE_GLOB = "/sys/bus/i2c/devices/1-0032/rtc/rtc*/time"  # the RX8130 clock, read by its driver


def find_reference(pattern: str = REFERENCE_GLOB) -> Optional[str]:
    """The clock chip's ``time`` file, or None when this machine has none."""
    found = sorted(glob.glob(pattern))
    return found[0] if len(found) == 1 else None


def read_reference(path: str) -> str:
    """Read the clock chip through its driver (changes nothing); OSError when the bus is silent."""
    with open(path) as f:
        text = f.read()
    if not text.strip():
        raise OSError("empty read")
    return text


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


class Watcher:
    """The watcher's logic, apart from the clock and the bus so tests can drive it.

    ``reference`` reads a second chip on the same bus and raises OSError when it is silent;
    None means this machine has no such chip."""

    def __init__(self, paths: Paths, probe: Callable[[], int], stop_node: Callable[[], None],
                 now: Callable[[], float] = time.time, reference: Optional[Callable[[], Any]] = None,
                 log: Callable[[str], None] = _log) -> None:
        self.paths, self.probe, self.stop_node, self.now = paths, probe, stop_node, now
        self.reference, self.log = reference, log
        self.to_act = MISSES_TO_ACT if reference is not None else MISSES_TO_ACT_ALONE
        self.misses = 0
        self.outage_since: Optional[float] = None
        self.state: Optional[Dict[str, Any]] = None
        self.done = False

    def _record(self, state: Dict[str, Any]) -> None:
        if self.state is None or {k: v for k, v in state.items() if k != "at"} != \
                {k: v for k, v in self.state.items() if k != "at"}:
            self.state = state
            write_atomic(self.paths.cap_state, json.dumps(state) + "\n", 0o644)

    def _bus_answers(self) -> None:
        if self.outage_since is not None:
            self.log("cap watch: the bus answers again after %d s" % round(self.now() - self.outage_since))
            self.outage_since = None

    def _bus_silent(self) -> None:
        self.misses = 0
        if self.outage_since is None:
            self.outage_since = self.now()
            self.log("cap watch: the bus is not answering (the Cap and the clock chip are both silent); "
                     "not counting misses until it does")

    def step(self) -> None:
        """One look at the bus."""
        if self.done:
            return
        if present(self.probe):
            self._bus_answers()
            self.misses = 0
            self._record({"cap": "attached", "at": self.now()})
            return
        if self.reference is not None:
            try:
                self.reference()
            except OSError:
                self._bus_silent()
                return
            self._bus_answers()
        self.misses += 1
        if self.misses < self.to_act:
            return
        policy = appsettings.load(self.paths)["cap_removed"]
        if policy == "keep":
            self._record({"cap": "missing", "action": "kept running", "at": self.now()})
            return
        self._record({"cap": "missing", "action": "stopped the node", "at": self.now()})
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
    ref_path = find_reference()
    if ref_path is None:
        _log("cap watch: no clock chip at %s on this machine; acting on %d misses in a row (%d s)"
             % (REFERENCE_GLOB, MISSES_TO_ACT_ALONE, int(MISSES_TO_ACT_ALONE * EVERY_S)))
        reference = None
    else:
        reference = lambda: read_reference(ref_path)  # noqa: E731
    w = Watcher(paths, read_id, _stop_node, reference=reference)
    while running["on"] and not w.done:
        w.step()
        time.sleep(EVERY_S)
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
