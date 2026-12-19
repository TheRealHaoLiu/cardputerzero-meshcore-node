"""The tile's side of the helper's socket: one JSON line per request, one per reply."""

import json
import socket
from typing import Any, Dict

from .config import SOCKET_PATH


class HelperError(RuntimeError):
    """The helper refused a request (the text is for the screen)."""


class HelperGone(HelperError):
    """The helper is not reachable (not installed, no permission, or it went away)."""


READ_ONLY = ("status", "node_info", "pair_status", "ports", "interfaces", "stats_live", "node_position")  # safe to send again


class Client:
    def __init__(self, path: str = SOCKET_PATH, timeout: float = 25.0) -> None:
        self.path, self.timeout = path, timeout
        self.sock = None  # type: Any
        self.buf = b""

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)  # connecting starts the helper (socket activation)
        except OSError as exc:
            s.close()
            raise HelperGone(exc.strerror or str(exc)) from None
        self.sock, self.buf = s, b""

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def call(self, cmd: str, **args: Any) -> Dict[str, Any]:
        for attempt in (0, 1):  # a read-only request goes once more if the helper restarted
            if self.sock is None:
                self.connect()
            try:
                self.sock.sendall(json.dumps({"cmd": cmd, "args": args}).encode() + b"\n")
                while b"\n" not in self.buf:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        raise OSError("closed")
                    self.buf += chunk
            except OSError as exc:
                self.close()
                if attempt == 0 and cmd in READ_ONLY:
                    continue
                raise HelperGone(str(exc)) from None
            line, self.buf = self.buf.split(b"\n", 1)
            reply = json.loads(line)
            if not reply.pop("ok", False):
                raise HelperError(reply.get("error", "failed"))
            return reply
        raise HelperGone("no reply")
