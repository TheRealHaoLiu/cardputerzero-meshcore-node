"""Drawing and pages, in the look of the launcher's Settings: a vertical roller with the chosen
row large in the middle on a grey band, a split screen with a second roller for the items, a value
roller for choices and a two-line list page. Blue takes the place of the launcher's orange."""

import time
from typing import Any, Callable, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from .screen import H, W, font

BG, FG, BAND = (0, 0, 0), (255, 255, 255), (40, 40, 40)
NEAR, FAR = (150, 150, 150), (85, 85, 85)
BLUE, ARROW, GREEN, SELBLUE = (70, 160, 255), (30, 190, 255), (40, 200, 90), (22, 62, 112)
HINT, WARN = (120, 120, 120), (255, 110, 110)
CY = 88  # centre line of a roller
OFFS = {0: 0, 1: 30, 2: 54}


def clean(text: str) -> str:
    """Drop characters the launcher's font cannot draw (emoji in node names)."""
    return "".join(c for c in text if ord(c) < 0x10000).strip()


def fit(d: ImageDraw.ImageDraw, text: str, fnt, maxw: int) -> str:
    if d.textlength(text, font=fnt) <= maxw:
        return text
    while text and d.textlength(text + "…", font=fnt) > maxw:
        text = text[:-1]
    return text + "…"


def wrap(d: ImageDraw.ImageDraw, text: str, fnt, maxw: int) -> List[str]:
    lines, line = [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if d.textlength(trial, font=fnt) <= maxw:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


class Item:
    """One row. kind: switch (value is a bool), choice or page (value is text), action, info."""

    def __init__(self, label: str, kind: str, value: Callable[[], Any] = lambda: None,
                 run: Optional[Callable[[], None]] = None, help: str = "") -> None:
        self.label, self.kind, self.value, self.run, self.help = label, kind, value, run, help


def chevron(d: ImageDraw.ImageDraw, cx: int, cy: int, up: bool) -> None:
    s = 7
    pts = [(cx - s, cy + s // 2), (cx, cy - s // 2), (cx + s, cy + s // 2)] if up else \
          [(cx - s, cy - s // 2), (cx, cy + s // 2), (cx + s, cy - s // 2)]
    d.line(pts, fill=BLUE, width=3, joint="curve")


def roller(d: ImageDraw.ImageDraw, labels: Sequence[str], sel: int, x: int, maxw: int,
           sizes=(20, 15, 12), center: bool = False, chev_x: Optional[int] = None,
           right: Optional[Callable[[int, int, int, bool], None]] = None) -> None:
    """Draw labels as a roller around ``sel``. ``right(i, y, dist, selected)`` draws the row's tail."""
    fonts = {k: font(v) for k, v in zip((0, 1, 2), sizes)}
    for dist in (2, 1, 0):  # far first, so the chosen row is drawn on top
        for sign in ((-1, 1) if dist else (1,)):
            i = sel + sign * dist
            if not 0 <= i < len(labels):
                continue
            y = CY + sign * OFFS[dist]
            color = (FG, NEAR, FAR)[dist]
            text = fit(d, labels[i], fonts[dist], maxw)
            if center:
                d.text((x, y), text, font=fonts[dist], fill=color, anchor="mm")
            else:
                d.text((x, y), text, font=fonts[dist], fill=color, anchor="lm")
            if right:
                right(i, y, dist, dist == 0)
    if chev_x is not None:
        if sel > 0:
            chevron(d, chev_x, 28, True)
        if sel < len(labels) - 1:
            chevron(d, chev_x, 152, False)


def band(d: ImageDraw.ImageDraw, x0: int = 0, x1: int = 312) -> None:
    d.rectangle((x0, CY - 19, x1, CY + 19), fill=BAND)


def ring(d: ImageDraw.ImageDraw, cx: int, cy: int, on: bool, dim: bool) -> None:
    r = 7
    if on:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(GREEN if not dim else (30, 110, 60)), width=3)
    else:
        c = BLUE if not dim else (40, 80, 130)
        d.line((cx - r + 1, cy - r + 1, cx + r - 1, cy + r - 1), fill=c, width=3)
        d.line((cx - r + 1, cy + r - 1, cx + r - 1, cy - r + 1), fill=c, width=3)


class Page:
    """A screen. ``help`` is the bottom line (marquee when long)."""

    title = "MeshCore"

    def draw(self, app: "Any", d: ImageDraw.ImageDraw) -> str:  # returns the bottom hint
        raise NotImplementedError

    def key(self, app: "Any", code: int) -> None:
        raise NotImplementedError

    def tick(self, app: "Any") -> bool:
        return False


class RollerPage(Page):
    """A roller of items: top level (``side`` None: centred) or the split screen (``side`` is the
    parent's labels and chosen index, drawn dim on the left)."""

    def __init__(self, items: Callable[[], List[Item]], side: Optional[Tuple[List[str], int]] = None,
                 sel: int = 0) -> None:
        self.items, self.side, self.sel = items, side, sel
        self.moved = time.monotonic()

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        items = self.items()
        self.sel = max(0, min(self.sel, len(items) - 1))
        band(d)
        labels = [i.label for i in items]
        if self.side is None:
            roller(d, labels, self.sel, 156, 300, (21, 16, 12), center=True, chev_x=156)
        else:
            names, idx = self.side
            roller(d, names, idx, 8, 100, (14, 12, 10))
            d.polygon([(114, CY - 8), (126, CY), (114, CY + 8)], fill=ARROW)

            def tail(i: int, y: int, dist: int, selected: bool) -> None:
                it = items[i]
                dim = dist > 0
                if it.kind == "switch":
                    ring(d, 304, y, bool(it.value()), dim)
                elif it.kind in ("choice", "page") and it.value() not in (None, ""):
                    d.text((310, y), fit(d, str(it.value()), font(12), 66), font=font(12),
                           fill=(FG if not dim else FAR) if it.kind == "choice" else NEAR, anchor="rm")
                elif it.kind == "page":
                    d.text((310, y), "›", font=font(16), fill=NEAR if not dim else FAR, anchor="rm")

            roller(d, labels, self.sel, 134, 114, (15, 13, 11), chev_x=222, right=tail)
        return items[self.sel].help if items else ""

    def key(self, app: Any, code: int) -> None:
        items = self.items()
        if code in app.UP and self.sel > 0:
            self.sel -= 1
            self.moved = time.monotonic()
        elif code in app.DOWN and self.sel < len(items) - 1:
            self.sel += 1
            self.moved = time.monotonic()
        elif code in app.OK and items:
            it = items[self.sel]
            if it.run:
                it.run()
            elif it.help:
                app.say(it.help, 5)
        elif code == app.K_HELP and items and items[self.sel].help:
            app.say(items[self.sel].help, 6)


class ValuePage(Page):
    """A setting's value roller: the setting's name on the band, the choices beside it."""

    def __init__(self, label: str, choices: List[Tuple[Any, str]], current: Any,
                 on_set: Callable[[Any], None], help: str = "") -> None:
        self.label, self.choices, self.on_set, self.help = label, choices, on_set, help
        self.sel = next((i for i, (v, _) in enumerate(choices) if v == current), 0)

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        band(d)
        d.text((10, CY), fit(d, self.label, font(16), 128), font=font(16), fill=FG, anchor="lm")
        d.polygon([(142, CY - 8), (154, CY), (142, CY + 8)], fill=ARROW)
        roller(d, [t for _, t in self.choices], self.sel, 166, 140, (16, 13, 11), chev_x=236)
        return "ENTER sets it, ESC leaves it. " + self.help

    def key(self, app: Any, code: int) -> None:
        if code in app.UP and self.sel > 0:
            self.sel -= 1
        elif code in app.DOWN and self.sel < len(self.choices) - 1:
            self.sel += 1
        elif code in app.OK:
            value = self.choices[self.sel][0]
            app.pop()
            self.on_set(value)


class ListPage(Page):
    """Two-line rows (name, then a small grey line), state on the right, the chosen row in blue."""

    def __init__(self, header: Callable[[], str], rows: Callable[[], List[Tuple[str, str, str]]],
                 on_ok: Callable[[int], None], keys: str = "OK:open ESC:back",
                 on_key: Optional[Callable[[int, int], None]] = None) -> None:
        self.header, self.rows, self.on_ok, self.keys, self.on_key = header, rows, on_ok, keys, on_key
        self.sel = 0

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        rows = self.rows()
        self.sel = max(0, min(self.sel, len(rows) - 1))
        d.text((8, 40), fit(d, self.header(), font(15), 300), font=font(15), fill=BLUE, anchor="lm")
        top = max(0, min(self.sel - 1, len(rows) - 3))
        for n, (title, sub, state) in enumerate(rows[top:top + 3]):
            y = 54 + n * 32
            chosen = top + n == self.sel
            if chosen:
                d.rounded_rectangle((4, y - 2, 314, y + 30), 4, fill=SELBLUE)
            d.text((10, y + 1), fit(d, title, font(14), 210), font=font(14), fill=BLUE if chosen else FG)
            d.text((10, y + 17), fit(d, sub, font(10), 250), font=font(10), fill=NEAR)
            if state:
                d.text((308, y + 1), state, font=font(11), fill=NEAR, anchor="ra")
        return "\x00" + self.keys

    def key(self, app: Any, code: int) -> None:
        n = len(self.rows())
        if code in app.UP and self.sel > 0:
            self.sel -= 1
        elif code in app.DOWN and self.sel < n - 1:
            self.sel += 1
        elif code in app.OK and n:
            self.on_ok(self.sel)
        elif self.on_key and n:
            self.on_key(code, self.sel)


class InfoPage(Page):
    def __init__(self, title: str, lines: Callable[[], List[Tuple[str, str]]],
                 refresh: Optional[Callable[[], None]] = None, every: float = 15.0) -> None:
        self.title, self.lines, self.refresh, self.every = title, lines, refresh, every
        self.next = 0.0

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        d.text((8, 40), self.title, font=font(15), fill=BLUE, anchor="lm")
        for n, (label, value) in enumerate(self.lines()):
            y = 58 + n * 19
            d.text((10, y), label, font=font(12), fill=NEAR)
            d.text((110, y - 1), fit(d, value, font(14), 200), font=font(14), fill=FG)
        return "\x00ESC:back"

    def tick(self, app: Any) -> bool:
        if self.refresh and time.monotonic() >= self.next:
            self.next = time.monotonic() + self.every
            self.refresh()
            return True
        return False

    def key(self, app: Any, code: int) -> None:
        pass


class HelpPage(Page):
    def __init__(self, title: str, paragraphs: List[str]) -> None:
        self.title, self.paragraphs, self.top = title, paragraphs, 0

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        f = font(12)
        lines: List[str] = []
        for p in self.paragraphs:
            lines += wrap(d, p, f, 300) + [""]
        self.top = max(0, min(self.top, max(0, len(lines) - 7)))
        d.text((8, 36), self.title, font=font(15), fill=BLUE, anchor="lm")
        for n, line in enumerate(lines[self.top:self.top + 7]):
            d.text((8, 52 + n * 14), line, font=f, fill=FG)
        if self.top > 0:
            chevron(d, 306, 50, True)
        if self.top + 7 < len(lines):
            chevron(d, 306, 150, False)
        return "\x00F/X:scroll ESC:back"

    def key(self, app: Any, code: int) -> None:
        if code in app.UP:
            self.top = max(0, self.top - 2)
        elif code in app.DOWN:
            self.top += 2


class EntryPage(Page):
    """Type a value: digits (a port) or an address (digits, a-f, dot, slash, colon)."""

    def __init__(self, title: str, prompt: str, chars: str, on_ok: Callable[[str], None],
                 initial: str = "", maxlen: int = 43) -> None:
        self.title, self.prompt, self.chars, self.on_ok = title, prompt, chars, on_ok
        self.text, self.maxlen = initial, maxlen

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        d.text((8, 40), self.title, font=font(15), fill=BLUE, anchor="lm")
        for n, line in enumerate(wrap(d, self.prompt, font(12), 300)):
            d.text((8, 60 + n * 14), line, font=font(12), fill=NEAR)
        d.rounded_rectangle((8, 96, 312, 128), 5, fill=BAND, outline=BLUE)
        shown = self.text + "_"
        d.text((16, 112), fit(d, shown[-30:], font(16), 288), font=font(16), fill=FG, anchor="lm")
        return "\x00ENTER:ok DEL:erase ESC:cancel"

    def key(self, app: Any, code: int) -> None:
        if code in app.OK:
            if self.text:
                app.pop()
                self.on_ok(self.text)
        elif code == app.K_BACKSPACE:
            self.text = self.text[:-1]
        else:
            ch = app.char_for(code)
            if ch and ch in self.chars and len(self.text) < self.maxlen:
                self.text += ch


def draw_marquee(d: ImageDraw.ImageDraw, text: str, y: int, since: float, color=HINT) -> bool:
    """One line at the bottom; a line longer than the screen slides sideways. True if sliding."""
    f = font(11)
    width = d.textlength(text, font=f)
    over = width - (W - 12)
    if over <= 0:
        d.text((6, y), text, font=f, fill=color, anchor="lm")
        return False
    cycle = over / 30.0 + 2.0
    phase = (time.monotonic() - since) % cycle
    off = min(max(phase - 1.0, 0.0) * 30.0, over)
    d.text((6 - off, y), text, font=f, fill=color, anchor="lm")
    return True
