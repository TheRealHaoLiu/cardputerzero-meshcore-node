"""The root helper: a socket-activated daemon that answers one JSON line per request.

    {"cmd": "<action>", "args": {...}}  ->  {"ok": true, ...}  or  {"ok": false, "error": "..."}

systemd passes the listening socket (``LISTEN_FDS``); the helper exits after IDLE_S seconds
without a client and systemd starts it again on the next connection. Command line:
``python3 -m meshcore_node.helper`` serves; ``--apply-nft`` loads the firewall table from the
current settings (the boot unit); ``--remove-nft`` drops the table (prerm).
"""

import json
import os
import socket
import sys
import threading
import time
from typing import Any, Dict

from .actions import ActionError, Actions
from .validate import Invalid

IDLE_S = 60.0
MAX_LINE = 4096
LISTEN_FDS_START = 3


def handle_line(actions: Actions, line: bytes) -> Dict[str, Any]:
    try:
        req = json.loads(line)
        if not isinstance(req, dict):
            raise Invalid("a request is an object")
        reply = actions.call(req.get("cmd"), req.get("args") or {})
        return {"ok": True, **reply}
    except Invalid as exc:
        return {"ok": False, "error": str(exc)}
    except ActionError as exc:
        return {"ok": False, "error": str(exc)}
    except ValueError:
        return {"ok": False, "error": "bad request"}
    except Exception as exc:  # a bug must not take the helper down
        sys.stderr.write(f"helper: unexpected error: {exc!r}\n")
        return {"ok": False, "error": "internal error"}


class Server:
    def __init__(self, listener: socket.socket, actions: Actions, idle: float = IDLE_S) -> None:
        self.listener, self.actions, self.idle = listener, actions, idle
        self.lock = threading.Lock()  # one action at a time
        self.clients = 0
        self.last = time.monotonic()
        self.stop = False

    def serve_client(self, conn: socket.socket) -> None:
        buf = b""
        try:
            conn.settimeout(30.0)
            while True:
                while b"\n" not in buf:
                    if len(buf) > MAX_LINE:
                        return
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += chunk
                line, buf = buf.split(b"\n", 1)
                with self.lock:
                    reply = handle_line(self.actions, line)
                conn.sendall(json.dumps(reply).encode() + b"\n")
                self.last = time.monotonic()
        except (OSError, socket.timeout):
            return
        finally:
            conn.close()
            self.clients -= 1
            self.last = time.monotonic()

    def run(self) -> None:
        self.listener.settimeout(1.0)
        while not self.stop:
            try:
                conn, _ = self.listener.accept()
            except socket.timeout:
                if self.clients == 0 and time.monotonic() - self.last > self.idle:
                    return
                continue
            self.clients += 1
            threading.Thread(target=self.serve_client, args=(conn,), daemon=True).start()


def main(argv: "list[str]") -> int:
    actions = Actions()
    if argv == ["--apply-nft"]:
        try:
            actions.nft_apply()
        except (Invalid, ActionError) as exc:
            sys.stderr.write(f"helper: {exc}\n")
            return 1
        return 0
    if argv == ["--remove-nft"]:
        actions.nft_remove()
        return 0
    if argv:
        sys.stderr.write(__doc__ or "")
        return 2
    if int(os.environ.get("LISTEN_FDS", "0")) < 1 or os.environ.get("LISTEN_PID") != str(os.getpid()):
        sys.stderr.write("helper: no socket from systemd (it is socket-activated)\n")
        return 1
    listener = socket.socket(fileno=LISTEN_FDS_START)
    Server(listener, actions).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
