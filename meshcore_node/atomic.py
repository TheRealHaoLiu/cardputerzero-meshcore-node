"""Atomic file replacement: write a temporary file next to the target, fsync, rename.

A file that already exists keeps its mode, owner and group (a settings file the node reads as its
own user must stay readable to it); a new file gets ``mode`` and the writer's owner.
"""

import os
import tempfile
from pathlib import Path
from typing import Optional


def write_atomic(path: Path, data: str, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        st = os.stat(path)
        keep = (st.st_mode & 0o7777, st.st_uid, st.st_gid)
    except FileNotFoundError:
        keep = None
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if keep is not None:
            os.chmod(tmp, keep[0])
            if (keep[1], keep[2]) != (os.geteuid(), os.getegid()):
                try:
                    os.chown(tmp, keep[1], keep[2])
                except PermissionError:
                    pass  # not root (tests): the owner cannot be kept, the content still is
        else:
            os.chmod(tmp, 0o644 if mode is None else mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    dfd = os.open(path.parent, os.O_RDONLY)  # make the rename itself durable
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
