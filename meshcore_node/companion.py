"""A read-only look at the node through the proxy's observer port: its name and contact count.

Speaks the companion protocol's framing (`<` + 2-byte length + payload to the node, `>` back):
CMD_APP_START answered by RESP_SELF_INFO (the name ends the frame), CMD_GET_CONTACTS answered
by RESP_CONTACTS_START (the count). Sends nothing else.
"""

import socket
import struct
import time
from typing import Dict, Optional

CMD_APP_START, CMD_GET_CONTACTS = 1, 4
RESP_CONTACTS_START, RESP_SELF_INFO = 2, 5
SELF_INFO_NAME_AT = 58  # response code, 3 bytes, the 32-byte key, 8 + 4 + 8 + 2 bytes of settings


def frame(payload: bytes) -> bytes:
    return b"<" + struct.pack("<H", len(payload)) + payload


def parse(buf: bytes):
    """Yield (payload, rest) for each complete `>` frame in ``buf``; skips noise."""
    frames = []
    while True:
        i = buf.find(b">")
        if i < 0 or len(buf) < i + 3:
            return frames, buf[i:] if i >= 0 else b""
        n = struct.unpack("<H", buf[i + 1:i + 3])[0]
        if len(buf) < i + 3 + n:
            return frames, buf[i:]
        frames.append(buf[i + 3:i + 3 + n])
        buf = buf[i + 3 + n:]


def _wait_for(sock: socket.socket, code: int, deadline: float) -> Optional[bytes]:
    buf = b""
    while time.monotonic() < deadline:
        sock.settimeout(max(0.05, deadline - time.monotonic()))
        try:
            chunk = sock.recv(4096)
        except (socket.timeout, OSError):
            return None
        if not chunk:
            return None
        buf += chunk
        frames, buf = parse(buf)
        for f in frames:
            if f and f[0] == code:
                return f
    return None


def look(host: str, port: int, timeout: float = 4.0) -> Dict[str, object]:
    """``{"name": ..., "contacts": ...}``; empty when the node did not answer."""
    out: Dict[str, object] = {}
    deadline = time.monotonic() + timeout
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return out
    with sock:
        sock.sendall(frame(bytes([CMD_APP_START, 3, 0, 0, 0, 0, 0, 0]) + b"settings"))
        info = _wait_for(sock, RESP_SELF_INFO, deadline)
        if info is not None and len(info) >= SELF_INFO_NAME_AT:
            out["name"] = info[SELF_INFO_NAME_AT:].decode("utf-8", "replace")
        sock.sendall(frame(bytes([CMD_GET_CONTACTS])))
        start = _wait_for(sock, RESP_CONTACTS_START, deadline)
        if start is not None and len(start) >= 5:
            out["contacts"] = struct.unpack("<I", start[1:5])[0]
    return out
