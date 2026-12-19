"""The node's settings file (`key = value` lines): read, and change one key in place.

Only the two keys in :data:`EDITABLE` can be written by the helper (the migration also sets
``tcp_port``); every other line, comment and blank
line stays as it is.
"""

import re
from pathlib import Path
from typing import Dict

from .atomic import write_atomic

EDITABLE = {"ble": ("true", "false"), "ble_pairing": ("passkey", "justworks")}
_LINE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$")


class SettingsError(ValueError):
    pass


def read(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        text = path.read_text()
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def set_key(path: Path, key: str, value: str) -> None:
    if key not in EDITABLE or value not in EDITABLE[key]:
        raise SettingsError(f"{key} = {value} is not allowed")
    _write_key(path, key, value)


def _write_key(path: Path, key: str, value: str, comment: str = "") -> None:
    """Change ``key`` in place, or append it (after ``comment``) when it is not there. For the
    package's own migration (``tcp_port``); the helper's actions go through :func:`set_key`."""
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        lines = []
    done = False
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m and m.group(1) == key and not line.lstrip().startswith("#"):
            lines[i] = f"{key} = {value}"
            done = True
    if not done:
        if comment:
            lines.append(comment)
        lines.append(f"{key} = {value}")
    write_atomic(path, "\n".join(lines) + "\n")
