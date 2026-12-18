import socket
import struct
import threading

from meshcore_node import companion


def self_info(name: bytes) -> bytes:
    return bytes([5, 1, 22, 22]) + b"K" * 32 + bytes(8) + bytes(4) + bytes(8) + bytes(2) + name


def serve(frames_for):
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)

    def run():
        conn, _ = ls.accept()
        with conn:
            buf = b""
            while True:
                data = conn.recv(1024)
                if not data:
                    return
                buf += data
                while len(buf) >= 3:
                    n = struct.unpack("<H", buf[1:3])[0]
                    if len(buf) < 3 + n:
                        break
                    payload, buf = buf[3:3 + n], buf[3 + n:]
                    for out in frames_for(payload):
                        conn.sendall(b">" + struct.pack("<H", len(out)) + out)
    threading.Thread(target=run, daemon=True).start()
    return ls.getsockname()[1]


def test_look_reads_name_and_contacts_and_sends_nothing_else():
    seen = []

    def reply(p):
        seen.append(p[0])
        if p[0] == 1:
            return [self_info("TRHL node".encode())]
        if p[0] == 4:
            return [bytes([2]) + struct.pack("<I", 42)]
        return []
    port = serve(reply)
    assert companion.look("127.0.0.1", port) == {"name": "TRHL node", "contacts": 42}
    assert seen == [1, 4]  # app start, get contacts: nothing that changes anything


def test_look_when_nothing_listens_or_answers():
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    port = ls.getsockname()[1]
    ls.close()
    assert companion.look("127.0.0.1", port, timeout=0.5) == {}
    silent = serve(lambda p: [])
    assert companion.look("127.0.0.1", silent, timeout=0.5) == {}


def test_parse_skips_noise_and_splits_frames():
    buf = b"xx>" + struct.pack("<H", 2) + b"ab>" + struct.pack("<H", 1) + b"c>" + struct.pack("<H", 9)
    frames, rest = companion.parse(buf)
    assert frames == [b"ab", b"c"] and rest.startswith(b">")
