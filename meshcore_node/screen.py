"""Framebuffer, keyboard and the test hooks. Same approach as the launcher's own apps:
draw an RGB image, convert to RGB565, write /dev/fb0; read keys from evdev.

Test hooks (environment): ``MCN_SCREEN_PNG`` saves each frame to that PNG instead of the
framebuffer; ``MCN_TEST_KEYS`` is a FIFO read as extra keyboard: lines ``<code> <1|0>`` (a key
down or up) and ``snap <name>`` (save the current frame as ``<MCN_SNAP_DIR>/<name>.png``).
"""

import fcntl
import mmap
import os
import select
import struct
from typing import List, Optional, Tuple

from PIL import Image, ImageFont

W, H = 320, 170
FBDEV = os.environ.get("MCN_FBDEV", "/dev/fb0")
KEYDEV = os.environ.get("MCN_KEYDEV", "/dev/input/event3")
SCREEN_PNG = os.environ.get("MCN_SCREEN_PNG")
TEST_KEYS = os.environ.get("MCN_TEST_KEYS")
FONT_DIR = os.environ.get("MCN_FONT_DIR", "/usr/share/APPLaunch/share/font/")
FBIOBLANK = 0x4611
EVENT = struct.Struct("llHHi")
EV_KEY = 1


def font(size: int, bold: bool = False):
    for name in (("Montserrat-Bold.ttf",) if bold else ()) + ("DejaVuSans.ttf",):
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
        except OSError:
            pass
    return ImageFont.load_default()


class Screen:
    def __init__(self) -> None:
        self.fd: Optional[int] = None
        self.last: Optional[Image.Image] = None
        if SCREEN_PNG:
            return
        self.fd = os.open(FBDEV, os.O_RDWR)
        self.map = mmap.mmap(self.fd, W * H * 2)
        try:
            fcntl.ioctl(self.fd, FBIOBLANK, 0)
        except OSError:
            pass

    def show(self, img: Image.Image) -> None:
        self.last = img
        if SCREEN_PNG:
            img.save(SCREEN_PNG)
            return
        import numpy as np  # only on the device; keeps tests light

        a = np.asarray(img.convert("RGB"), dtype=np.uint16)
        rgb565 = ((a[:, :, 0] >> 3) << 11) | ((a[:, :, 1] >> 2) << 5) | (a[:, :, 2] >> 3)
        self.map.seek(0)
        self.map.write(rgb565.astype("<u2").tobytes())


class Keys:
    """Key events as ``(code, is_down)``, and ``("snap", name)`` test lines. Auto-repeat is dropped."""

    def __init__(self) -> None:
        self.fds: List[int] = []
        self.test: Optional[int] = None
        try:
            self.fds.append(os.open(KEYDEV, os.O_RDONLY | os.O_NONBLOCK))
        except OSError:
            if not TEST_KEYS:
                raise
        if TEST_KEYS:
            self.test = os.open(TEST_KEYS, os.O_RDWR | os.O_NONBLOCK)
            self.fds.append(self.test)
        self.buf = b""

    def read(self, timeout: float) -> List[Tuple[object, object]]:
        out: List[Tuple[object, object]] = []
        ready, _, _ = select.select(self.fds, [], [], timeout)
        for fd in ready:
            try:
                data = os.read(fd, 4096)
            except OSError:
                continue
            if fd == self.test:
                self.buf += data
                *lines, self.buf = self.buf.split(b"\n")
                for line in lines:
                    parts = line.split()
                    try:
                        if len(parts) == 2 and parts[0] == b"snap":
                            out.append(("snap", parts[1].decode()))
                        elif len(parts) == 2:
                            out.append((int(parts[0]), parts[1] == b"1"))
                    except ValueError:
                        pass
                continue
            for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, typ, code, value = EVENT.unpack_from(data, i)
                if typ == EV_KEY and value in (0, 1):
                    out.append((code, value == 1))
        return out
