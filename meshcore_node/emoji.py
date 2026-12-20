"""Emoji in free text (node, contact and channel names): split a string into plain runs and emoji
clusters, and draw each cluster from Noto Color Emoji scaled to the text height.

The launcher's fonts (DejaVu Sans, Montserrat) have no emoji. Debian's ``fonts-noto-color-emoji``
has one bitmap size (109 px); each cluster is drawn there once, scaled to the text height and kept
(the cache is keyed by cluster and height). A cluster keeps its variation selectors, skin tones,
joiners (ZWJ), flag pairs, keycaps and tag sequences together. With the font missing, or a cluster
it cannot draw, the cluster shows as an empty box, as before. Pillow with raqm (Debian's) shapes
joined sequences into their single glyph; without it a joined sequence falls back to its parts.
"""

import os
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

FONT_PATHS = ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",)
BITMAP_SIZE = 109              # the only size the CBDT font has
HEIGHT_FACTOR = 1.2            # drawn this much taller than the text's font size
BOX = "\u25a1"

ZWJ, VS16, KEYCAP = "\u200d", "\ufe0f", "\u20e3"
_BMP_EMOJI = set()
for _lo, _hi in ((0x231A, 0x231B), (0x23E9, 0x23EC), (0x23F0, 0x23F0), (0x23F3, 0x23F3),
                 (0x25FD, 0x25FE), (0x2614, 0x2615), (0x2648, 0x2653), (0x267F, 0x267F),
                 (0x2693, 0x2693), (0x26A1, 0x26A1), (0x26AA, 0x26AB), (0x26BD, 0x26BE),
                 (0x26C4, 0x26C5), (0x26CE, 0x26CE), (0x26D4, 0x26D4), (0x26EA, 0x26EA),
                 (0x26F2, 0x26F3), (0x26F5, 0x26F5), (0x26FA, 0x26FA), (0x26FD, 0x26FD),
                 (0x2705, 0x2705), (0x270A, 0x270B), (0x2728, 0x2728), (0x274C, 0x274C),
                 (0x274E, 0x274E), (0x2753, 0x2755), (0x2757, 0x2757), (0x2795, 0x2797),
                 (0x27B0, 0x27B0), (0x27BF, 0x27BF), (0x2B1B, 0x2B1C), (0x2B50, 0x2B50),
                 (0x2B55, 0x2B55)):
    _BMP_EMOJI.update(range(_lo, _hi + 1))


def _is_modifier(c: str) -> bool:
    return 0x1F3FB <= ord(c) <= 0x1F3FF


def _is_regional(c: str) -> bool:
    return 0x1F1E6 <= ord(c) <= 0x1F1FF


def _is_tag(c: str) -> bool:
    return 0xE0020 <= ord(c) <= 0xE007F


def _starts_emoji(text: str, i: int) -> bool:
    c = text[i]
    o = ord(c)
    if o >= 0x1F000 or o in _BMP_EMOJI:
        return True
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if nxt == VS16 and o > 0x7F:                     # a text symbol asked to show as emoji
        return True
    if c in "#*0123456789" and (nxt == KEYCAP or (nxt == VS16 and text[i + 2:i + 3] == KEYCAP)):
        return True
    return False


def _cluster_end(text: str, i: int) -> int:
    """The index after the emoji cluster that starts at ``i``."""
    c = text[i]
    j = i + 1
    if c in "#*0123456789":                          # keycap: digit, optional VS16, U+20E3
        if text[j:j + 1] == VS16:
            j += 1
        return j + 1 if text[j:j + 1] == KEYCAP else j
    if _is_regional(c):
        if j < len(text) and _is_regional(text[j]):
            j += 1
        return j
    while True:
        while j < len(text) and (text[j] == VS16 or _is_modifier(text[j]) or _is_tag(text[j])
                                 or text[j] == KEYCAP):
            j += 1
        if j + 1 < len(text) and text[j] == ZWJ and _starts_emoji(text, j + 1):
            j += 2
            continue
        return j


def split(text: str) -> List[Tuple[bool, str]]:
    """``text`` as a list of ``(is_emoji, piece)``; the pieces joined are ``text``."""
    out: List[Tuple[bool, str]] = []
    plain: List[str] = []
    i = 0
    while i < len(text):
        if _starts_emoji(text, i):
            if plain:
                out.append((False, "".join(plain)))
                plain = []
            j = _cluster_end(text, i)
            out.append((True, text[i:j]))
            i = j
        else:
            plain.append(text[i])
            i += 1
    if plain:
        out.append((False, "".join(plain)))
    return out


def has_emoji(text: str) -> bool:
    if text.isascii() and not any(c in text for c in "#*0123456789"):
        return False
    return any(e for e, _ in split(text))


# -- the font and the glyph cache ----------------------------------------------------------

_font: Dict[str, Optional[ImageFont.FreeTypeFont]] = {}
_cache: Dict[Tuple[str, int], Optional[Image.Image]] = {}


def _emoji_font() -> Optional[ImageFont.FreeTypeFont]:
    paths = (os.environ["MCN_EMOJI_FONT"],) if os.environ.get("MCN_EMOJI_FONT") else FONT_PATHS
    key = "|".join(paths)
    if key not in _font:
        f = None
        for path in paths:
            try:
                f = ImageFont.truetype(path, BITMAP_SIZE)
                break
            except OSError:
                pass
        _font[key] = f
    return _font[key]


def available() -> bool:
    return _emoji_font() is not None


def reset() -> None:
    """Forget the loaded font and every cached glyph (tests)."""
    _font.clear()
    _cache.clear()


def height_for(fnt) -> int:
    return max(8, int(round(getattr(fnt, "size", 12) * HEIGHT_FACTOR)))


def glyph(cluster: str, height: int) -> Optional[Image.Image]:
    """The cluster as an RGBA image ``height`` tall, or None when it cannot be drawn."""
    key = (cluster, height)
    if key in _cache:
        return _cache[key]
    img: Optional[Image.Image] = None
    f = _emoji_font()
    if f is not None:
        try:
            width_ = max(1, int(round(f.getlength(cluster))))
            big = Image.new("RGBA", (width_, int(BITMAP_SIZE * 1.18)), (0, 0, 0, 0))
            ImageDraw.Draw(big).text((0, 0), cluster, font=f, embedded_color=True)
            if big.getbbox() is not None:                    # something was drawn
                w = max(1, int(round(width_ * height / big.height)))
                img = big.resize((w, height), Image.LANCZOS)
        except (OSError, ValueError):
            img = None
    _cache[key] = img
    return img


# -- measuring and drawing ------------------------------------------------------------------

def _piece_width(d: ImageDraw.ImageDraw, is_emoji: bool, piece: str, fnt) -> float:
    if not is_emoji:
        return d.textlength(piece, font=fnt)
    g = glyph(piece, height_for(fnt))
    return g.width + 1 if g is not None else d.textlength(BOX, font=fnt)


def width(d: ImageDraw.ImageDraw, text: str, fnt) -> float:
    """The width ``text`` takes, emoji included. Plain text is exactly ``d.textlength``."""
    if not has_emoji(text):
        return d.textlength(text, font=fnt)
    return sum(_piece_width(d, e, p, fnt) for e, p in split(text))


def draw(d: ImageDraw.ImageDraw, xy: Tuple[float, float], text: str, fnt, fill, anchor: str = "la") -> None:
    """``d.text`` for text that may hold emoji. ``anchor`` is Pillow's two letters (l/m/r, then
    a/m/s); an emoji is centred on the text's line."""
    if not has_emoji(text):
        d.text(xy, text, font=fnt, fill=fill, anchor=anchor)
        return
    pieces = split(text)
    total = sum(_piece_width(d, e, p, fnt) for e, p in pieces)
    x, y = xy
    h_anchor, v_anchor = anchor[0], anchor[1]
    x -= {"l": 0.0, "m": total / 2.0, "r": total}[h_anchor]
    size = getattr(fnt, "size", 12)
    h = height_for(fnt)
    middle = {"m": 0.0, "a": size * 0.6, "s": -size * 0.35}[v_anchor]
    for is_emoji, piece in pieces:
        w = _piece_width(d, is_emoji, piece, fnt)
        g = glyph(piece, h) if is_emoji else None
        if g is not None:
            d._image.paste(g, (int(round(x)), int(round(y + middle - h / 2.0))), g)  # type: ignore[attr-defined]
        else:
            d.text((x, y), BOX if is_emoji else piece, font=fnt, fill=fill, anchor="l" + v_anchor)
        x += w


def fit(d: ImageDraw.ImageDraw, text: str, fnt, maxw: float) -> str:
    """``text`` cut (never inside an emoji cluster) with an ellipsis so it is at most ``maxw`` wide."""
    if width(d, text, fnt) <= maxw:
        return text
    units: List[str] = []
    for is_emoji, piece in split(text):
        units.extend([piece] if is_emoji else list(piece))
    while units and width(d, "".join(units) + "\u2026", fnt) > maxw:
        units.pop()
    return "".join(units) + "\u2026"
