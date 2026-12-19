"""Drawing and pages, in the look of the launcher's Settings: a vertical roller with the chosen
row large in the middle on a grey band, a split screen with a second roller for the items, a value
roller for choices and a two-line list page. Blue takes the place of the launcher's orange.

A chosen row whose name is wider than its column slides sideways (as the launcher's do) instead
of being cut; ``SLIDING`` tells the app to keep redrawing while one does.
"""

import time
from typing import Any, Callable, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from .screen import H, W, font

BG, FG, BAND = (0, 0, 0), (255, 255, 255), (40, 40, 40)
NEAR, FAR = (150, 150, 150), (85, 85, 85)
BLUE, ARROW, GREEN, SELBLUE = (70, 160, 255), (30, 190, 255), (40, 200, 90), (22, 62, 112)
HINT, WARN, YELLOW, RED = (120, 120, 120), (255, 110, 110), (240, 200, 40), (240, 80, 70)
CY = 88  # centre line of a roller
OFFS = {0: 0, 1: 30, 2: 54}
SLIDING = {"on": False}


def clean(text: str) -> str:
    """Drop characters the launcher's font cannot draw (emoji in node names)."""
    return "".join(c for c in text if ord(c) < 0x10000).strip()


def boxed(text: str) -> str:
    """Show characters the font cannot draw as a box (where they are kept, as in a name edit)."""
    return "".join(c if ord(c) < 0x10000 else "\u25a1" for c in text)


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


def slide(d: ImageDraw.ImageDraw, xy: Tuple[int, int], text: str, fnt, maxw: int, fill,
          since: float, anchor: str = "lm") -> None:
    """Text in a box ``maxw`` wide; when it is wider, it slides left and back, clipped to the box.
    ``anchor`` "lm" (left) or "mm" (centred) for text that fits."""
    width = d.textlength(text, font=fnt)
    if width <= maxw:
        d.text(xy, text, font=fnt, fill=fill, anchor=anchor)
        return
    SLIDING["on"] = True
    over = width - maxw
    cycle = over / 30.0 + 2.5
    phase = (time.monotonic() - since) % cycle
    off = min(max(phase - 1.0, 0.0) * 30.0, over)
    x0 = xy[0] - maxw // 2 if anchor == "mm" else xy[0]
    h = int(getattr(fnt, "size", 12) * 1.6) + 4
    layer = Image.new("RGBA", (int(maxw), h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-off, h // 2), text, font=fnt, fill=fill, anchor="lm")
    d._image.paste(layer, (int(x0), int(xy[1] - h // 2)), layer)  # type: ignore[attr-defined]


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
           right: Optional[Callable[[int, int, int, bool], None]] = None, since: float = 0.0) -> None:
    """Draw labels as a roller around ``sel``. ``right(i, y, dist, selected)`` draws the row's tail.
    The chosen label slides when it is too wide; the others are cut."""
    fonts = {k: font(v) for k, v in zip((0, 1, 2), sizes)}
    for dist in (2, 1, 0):  # far first, so the chosen row is drawn on top
        for sign in ((-1, 1) if dist else (1,)):
            i = sel + sign * dist
            if not 0 <= i < len(labels):
                continue
            y = CY + sign * OFFS[dist]
            color = (FG, NEAR, FAR)[dist]
            if dist == 0:
                slide(d, (x, y), labels[i], fonts[0], maxw, color, since, "mm" if center else "lm")
            else:
                d.text((x, y), fit(d, labels[i], fonts[dist], maxw), font=fonts[dist], fill=color,
                       anchor="mm" if center else "lm")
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
    """A screen. ``draw`` returns the bottom line: plain text slides when long; text starting
    with NUL is a key hint drawn as is."""

    title = "MeshCore"
    full = False  # True: the page draws its own header (the stats pages)

    def draw(self, app: "Any", d: ImageDraw.ImageDraw) -> str:
        raise NotImplementedError

    def key(self, app: "Any", code: int) -> None:
        raise NotImplementedError

    def tick(self, app: "Any") -> bool:
        return False


class RollerPage(Page):
    """A roller of items: a top level (``side`` None: names left, state right) or the split
    screen (``side`` is the parent's labels and chosen index, drawn dim on the left)."""

    def __init__(self, items: Callable[[], List[Item]], side: Optional[Tuple[List[str], int]] = None,
                 sel: int = 0, title: str = "MeshCore") -> None:
        self.items, self.side, self.sel, self.title = items, side, sel, title
        self.moved = time.monotonic()

    def _tail(self, d: ImageDraw.ImageDraw, items: List[Item], x: int, width: int):
        def tail(i: int, y: int, dist: int, selected: bool) -> None:
            it = items[i]
            dim = dist > 0
            if it.kind == "switch":
                ring(d, x - 6, y, bool(it.value()), dim)
            elif it.kind in ("choice", "page", "info") and it.value() not in (None, ""):
                text = str(it.value())
                color = (FG if not dim else FAR) if it.kind == "choice" else (NEAR if not dim else FAR)
                if selected and d.textlength(text, font=font(12)) > width:
                    slide(d, (x - width, y), text, font(12), width, color, self.moved)
                else:
                    d.text((x, y), fit(d, text, font(12), width), font=font(12), fill=color, anchor="rm")
            elif it.kind == "page":
                d.text((x, y), "›", font=font(16), fill=NEAR if not dim else FAR, anchor="rm")
        return tail

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        items = self.items()
        self.sel = max(0, min(self.sel, len(items) - 1))
        band(d)
        labels = [i.label for i in items]
        if self.side is None:
            roller(d, labels, self.sel, 14, 150, (19, 15, 12), chev_x=96,
                   right=self._tail(d, items, 306, 136), since=self.moved)
        else:
            names, idx = self.side
            roller(d, names, idx, 8, 100, (14, 12, 10), since=self.moved)
            d.polygon([(114, CY - 8), (126, CY), (114, CY + 8)], fill=ARROW)
            roller(d, labels, self.sel, 134, 114, (15, 13, 11), chev_x=222,
                   right=self._tail(d, items, 310, 66), since=self.moved)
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
        elif code == app.K_HELP and items:
            app.help_for(items[self.sel], self)


class ValuePage(Page):
    """A setting's value roller: the setting's name on the band, the choices beside it."""

    def __init__(self, label: str, choices: List[Tuple[Any, str]], current: Any,
                 on_set: Callable[[Any], None], help: str = "") -> None:
        self.label, self.choices, self.on_set, self.help = label, choices, on_set, help
        self.sel = next((i for i, (v, _) in enumerate(choices) if v == current), 0)
        self.since = time.monotonic()

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        band(d)
        slide(d, (10, CY), self.label, font(16), 128, FG, self.since)
        d.polygon([(142, CY - 8), (154, CY), (142, CY + 8)], fill=ARROW)
        roller(d, [t for _, t in self.choices], self.sel, 166, 140, (16, 13, 11), chev_x=236,
               since=self.since)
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
                d.text((308, y + 1), state, font=font(11), fill=GREEN if state in ("On", "Open") else NEAR,
                       anchor="ra")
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
    """Type a value: digits (a port), an address, a number with a sign, or free text (a name).

    Free text keeps characters the keyboard cannot type (emoji in a node name): they stay unless
    the cursor deletes them, and show as a box. Left and right move the cursor."""

    def __init__(self, title: str, prompt: str, chars: Optional[str], on_ok: Callable[[str], None],
                 initial: str = "", maxlen: int = 43, max_bytes: int = 0) -> None:
        self.title, self.prompt, self.chars, self.on_ok = title, prompt, chars, on_ok
        self.text, self.maxlen, self.max_bytes = initial, maxlen, max_bytes
        self.cur = len(initial)

    def _fits(self, text: str) -> bool:
        if len(text) > self.maxlen:
            return False
        return not self.max_bytes or len(text.encode("utf-8")) <= self.max_bytes

    def draw(self, app: Any, d: ImageDraw.ImageDraw) -> str:
        d.text((8, 40), self.title, font=font(15), fill=BLUE, anchor="lm")
        for n, line in enumerate(wrap(d, self.prompt, font(12), 300)[:2]):
            d.text((8, 60 + n * 14), line, font=font(12), fill=NEAR)
        d.rounded_rectangle((8, 96, 312, 128), 5, fill=BAND, outline=BLUE)
        f = font(16)
        shown = "".join(c if ord(c) < 0x10000 else "\u25a1" for c in self.text)
        before = shown[:self.cur]
        # keep the cursor in view
        start = 0
        while d.textlength(before[start:], font=f) > 270:
            start += 1
        x = 16
        d.text((x, 112), shown[start:], font=f, fill=FG, anchor="lm")
        cx = x + d.textlength(before[start:], font=f)
        d.line((cx, 101, cx, 123), fill=BLUE, width=2)
        if self.max_bytes:
            d.text((308, 138), f"{len(self.text.encode('utf-8'))}/{self.max_bytes} bytes", font=font(10),
                   fill=HINT, anchor="ra")
        return "\x00ENTER:ok DEL:erase \u2190\u2192:move ESC:cancel"

    def key(self, app: Any, code: int) -> None:
        if code in app.OK:
            if self.text:
                app.pop()
                self.on_ok(self.text)
        elif code == app.K_BACKSPACE:
            if self.cur > 0:
                self.text = self.text[:self.cur - 1] + self.text[self.cur:]
                self.cur -= 1
        elif code in app.LEFT_ARROW:
            self.cur = max(0, self.cur - 1)
        elif code in app.RIGHT_ARROW:
            self.cur = min(len(self.text), self.cur + 1)
        else:
            ch = app.char_for(code, free=self.chars is None)
            if ch and (self.chars is None or ch in self.chars):
                new = self.text[:self.cur] + ch + self.text[self.cur:]
                if self._fits(new):
                    self.text, self.cur = new, self.cur + 1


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


# -- the stats pages' pieces ---------------------------------------------------------------

def dots(d: ImageDraw.ImageDraw, n: int, i: int, right: int = 312, y: int = 13) -> None:
    for k in range(n):
        x = right - (n - 1 - k) * 9
        if k == i:
            d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=FG)
        else:
            d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=FAR)


def stat(d: ImageDraw.ImageDraw, x: int, y: int, label: str, value: str, color=FG, size: int = 17,
         maxw: int = 98) -> None:
    d.text((x, y), label, font=font(10), fill=NEAR)
    d.text((x, y + 12), fit(d, value, font(size, True), maxw), font=font(size, True), fill=color)


def graph(d: ImageDraw.ImageDraw, box: Tuple[int, int, int, int], lines: List[Tuple[List[float], Any]],
          lo: Optional[float] = None, hi: Optional[float] = None) -> None:
    """Line graph of each series (values oldest first) in ``box``; a shared scale."""
    x0, y0, x1, y1 = box
    d.rectangle(box, outline=(70, 70, 70))
    vals = [v for s, _ in lines for v in s]
    if not vals:
        d.text(((x0 + x1) // 2, (y0 + y1) // 2), "no data yet", font=font(10), fill=HINT, anchor="mm")
        return
    lo = min(vals) if lo is None else lo
    hi = max(vals) if hi is None else hi
    if hi - lo < 1e-9:
        hi, lo = hi + 1, lo - 1
    for series, color in lines:
        if len(series) < 2:
            continue
        n = len(series)
        pts = [(x0 + 2 + (x1 - x0 - 4) * i / (n - 1),
                y1 - 2 - (y1 - y0 - 4) * (min(max(v, lo), hi) - lo) / (hi - lo)) for i, v in enumerate(series)]
        d.line(pts, fill=color, width=1)


def bar(d: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, frac: float, color) -> None:
    d.rectangle((x, y, x + max(1, int(w * max(0.0, min(1.0, frac)))), y + h), fill=color)


def off_box(d: ImageDraw.ImageDraw, box: Tuple[int, int, int, int], text: str = "Recording is off") -> None:
    d.rectangle(box, outline=(70, 70, 70))
    d.text(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), text, font=font(11), fill=HINT, anchor="mm")
