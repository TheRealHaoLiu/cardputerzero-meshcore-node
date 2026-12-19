"""The app's one SQLite file, `/var/lib/cardputerzero-meshcore-node/app.db`.

    samples(t INTEGER PRIMARY KEY, data TEXT)   one row a minute: a JSON object of numbers
    meta(key TEXT PRIMARY KEY, value TEXT)      anything else the app keeps (last prune, ...)

One row per minute with every number in it, keyed by time, so a write appends to the end of one
B-tree (a few pages) instead of touching one place per series. Rows are written in one
transaction every 10 minutes (sampler.py) and deleted by age once a day; freed pages are reused,
there is no routine VACUUM. No position is ever stored.

The rollback journal (TRUNCATE), not WAL: the tile reads the file as another user with read
access only, which WAL cannot offer without write access to its -shm file. A reader that meets a
write in progress waits for it (busy timeout); writes take milliseconds.

Keys in a row (all optional): nf rssi snr (noise floor, last RSSI, last SNR); rx tx rxf rxd txf
txd rxe (packet counters since the node started); txa rxa (air time s); up (uptime s); q (send
queue); errf (error flags); stu (node storage kB); ct crep croom ccomp csens (contacts); pup prc
(proxy link up, reconnects); rft rfr (RF packets by payload type and route); chk chu (channel
packets known, unknown); sess (clients per port); u (unit states); nr (node restarts); cpu rss
(node CPU %, memory kB); bat batv (battery %, V); v5 (5 V on); cap (Cap answered).
"""

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = ("CREATE TABLE IF NOT EXISTS samples (t INTEGER PRIMARY KEY, data TEXT NOT NULL)",
          "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")


class Store:
    def __init__(self, path: Path, readonly: bool = False, timeout: float = 5.0) -> None:
        self.path, self.readonly = path, readonly
        if readonly:
            self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout)
        else:
            self.db = sqlite3.connect(str(path), timeout=timeout, isolation_level=None)
            self.db.execute("PRAGMA journal_mode=TRUNCATE")
            self.db.execute("PRAGMA synchronous=NORMAL")
            for stmt in SCHEMA:
                self.db.execute(stmt)

    def close(self) -> None:
        self.db.close()

    def write(self, rows: Iterable[Tuple[int, Dict[str, Any]]]) -> int:
        rows = [(int(t), json.dumps(d, separators=(",", ":"), sort_keys=True)) for t, d in rows]
        if not rows:
            return 0
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.executemany("INSERT OR REPLACE INTO samples (t, data) VALUES (?, ?)", rows)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return len(rows)

    def prune(self, before: int) -> int:
        cur = self.db.execute("DELETE FROM samples WHERE t < ?", (int(before),))
        return cur.rowcount

    def get_meta(self, key: str) -> Optional[str]:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def read(self, since: int, until: Optional[int] = None) -> List[Tuple[int, Dict[str, Any]]]:
        q = "SELECT t, data FROM samples WHERE t >= ?" + (" AND t <= ?" if until is not None else "")
        args = (int(since),) + ((int(until),) if until is not None else ())
        out = []
        for t, data in self.db.execute(q + " ORDER BY t", args):
            try:
                out.append((t, json.loads(data)))
            except ValueError:
                continue
        return out

    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM samples").fetchone()[0]


def read_recent(path: Path, since: int) -> Optional[List[Tuple[int, Dict[str, Any]]]]:
    """For the tile: the rows since ``since``, or None when the file cannot be read."""
    try:
        s = Store(path, readonly=True, timeout=2.0)
    except sqlite3.Error:
        return None
    try:
        return s.read(since)
    except sqlite3.Error:
        return None
    finally:
        s.close()


def series(rows: List[Tuple[int, Dict[str, Any]]], key: str) -> List[Tuple[int, float]]:
    return [(t, float(d[key])) for t, d in rows if isinstance(d.get(key), (int, float))]


def rate(rows: List[Tuple[int, Dict[str, Any]]], key: str, per: float = 60.0) -> List[Tuple[int, float]]:
    """Per-minute change of a counter; a drop (the node restarted) counts as a new start."""
    out = []
    prev: Optional[Tuple[int, float]] = None
    for t, v in series(rows, key):
        if prev is not None and t > prev[0]:
            d = v - prev[1]
            if d < 0:
                d = v
            out.append((t, d * per / (t - prev[0])))
        prev = (t, v)
    return out
