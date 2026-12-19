"""The statistics recorder (cardputerzero-meshcore-sampler.service, its own unprivileged user).

Once a minute it gathers one row (collect.sample; the contacts every 5 minutes), keeps the rows
in memory, and writes them in one transaction every 10 minutes and when it is stopped cleanly. At
most 10 minutes are lost on a power cut. Once a day it deletes rows older than "Keep for"
(settings.json, 7 days by default). "Record statistics" off: the helper stops and disables this
unit, and if it is started anyway it exits at once without opening the store.
"""

import signal
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import appsettings, collect
from .config import Paths
from .store import Store
from .system import Runner

SAMPLE_S = 60
FLUSH_S = 600
PRUNE_S = 86400
CONTACTS_EVERY = 5  # samples


class Sampler:
    def __init__(self, paths: Paths, store: Store, gather: Callable[[bool], Dict[str, Any]],
                 now: Callable[[], float] = time.time) -> None:
        self.paths, self.store, self.gather, self.now = paths, store, gather, now
        self.pending: List[Tuple[int, Dict[str, Any]]] = []
        self.n = 0
        t = now()
        self.next_sample = t
        self.last_flush = t
        last = store.get_meta("last_prune")
        self.next_prune = (float(last) + PRUNE_S) if last else t

    def tick(self) -> None:
        t = self.now()
        if t >= self.next_sample:
            row = self.gather(self.n % CONTACTS_EVERY == 0)
            self.n += 1
            self.pending.append((int(t), row))
            self.next_sample = max(self.next_sample + SAMPLE_S, t + 1)
        if t - self.last_flush >= FLUSH_S:
            self.flush()
        if t >= self.next_prune and not self.pending:
            self.prune()

    def flush(self) -> int:
        n = self.store.write(self.pending)
        self.pending = []
        self.last_flush = self.now()
        return n

    def prune(self) -> int:
        keep = appsettings.load(self.paths)["keep_days"]
        t = self.now()
        n = self.store.prune(int(t - keep * 86400))
        self.store.set_meta("last_prune", str(int(t)))
        self.next_prune = t + PRUNE_S
        return n

    def stop(self) -> int:
        return self.flush()


def make_gather(paths: Paths, runner: Runner) -> Callable[[bool], Dict[str, Any]]:
    state: Dict[str, Optional[Dict[str, Any]]] = {"prev": None}

    def gather(with_contacts: bool) -> Dict[str, Any]:
        row = collect.sample(paths, runner.run, with_contacts, state["prev"])
        state["prev"] = row.pop("_proc", None)
        return row
    return gather


def main(argv: "list[str]") -> int:
    paths = Paths()
    if not appsettings.load(paths)["record"]:
        print("Recording statistics is off (Settings > Statistics); nothing to do.")
        return 0
    store = Store(paths.store)
    s = Sampler(paths, store, make_gather(paths, Runner()))
    running = {"on": True}

    def term(*_: Any) -> None:
        running["on"] = False
    signal.signal(signal.SIGTERM, term)
    signal.signal(signal.SIGINT, term)
    try:
        while running["on"]:
            s.tick()
            end = time.monotonic() + 1.0
            while running["on"] and time.monotonic() < end:
                time.sleep(0.2)
    finally:
        n = s.stop()
        store.close()
        print(f"stopped; wrote {n} pending rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
