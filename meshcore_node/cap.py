"""The Cap LoRa-1262: is it on the header, and the watcher that acts when it goes.

The Cap is found by reading the ID register of its I/O expander (PI4IOE5V6408 at 0x43 on
I2C-1). That read changes nothing. It only answers while the EXT 5 V is on (probed 2026-12-18:
no answer with the Cap seated and the 5 V off), so the Cap cannot be looked for with the node off.

The watcher (``python3 -m meshcore_node.cap watch``, cardputerzero-meshcore-capwatch.service,
bound to meshcore-node.service) reads it every 2 s while the node runs. One miss was seen with
the Cap on, so it acts on three misses in a row: with the setting "Turn off and stay off" (the
default) it stops the node, whose ExecStopPost turns the 5 V off; with "Keep running" it only
records that the Cap is missing. Either way it records what it saw in ``cap.json`` in the run
directory, for the Status page. It writes that file only when the state changes.
"""

import fcntl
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
MISSES_TO_ACT = 3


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


class Watcher:
    """The watcher's logic, apart from the clock and the bus so tests can drive it."""

    def __init__(self, paths: Paths, probe: Callable[[], int], stop_node: Callable[[], None],
                 now: Callable[[], float] = time.time) -> None:
        self.paths, self.probe, self.stop_node, self.now = paths, probe, stop_node, now
        self.misses = 0
        self.state: Optional[Dict[str, Any]] = None
        self.done = False

    def _record(self, state: Dict[str, Any]) -> None:
        if self.state is None or {k: v for k, v in state.items() if k != "at"} != \
                {k: v for k, v in self.state.items() if k != "at"}:
            self.state = state
            write_atomic(self.paths.cap_state, json.dumps(state) + "\n", 0o644)

    def step(self) -> None:
        """One look at the bus."""
        if self.done:
            return
        if present(self.probe):
            self.misses = 0
            self._record({"cap": "attached", "at": self.now()})
            return
        self.misses += 1
        if self.misses < MISSES_TO_ACT:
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
    w = Watcher(paths, read_id, _stop_node)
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
