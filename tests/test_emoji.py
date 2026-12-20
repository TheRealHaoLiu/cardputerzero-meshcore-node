"""Emoji in free text: splitting into plain runs and clusters, widths, drawing with a stand-in
glyph (the Noto font is only on the device), the box when the font is missing, and plain text
drawing exactly as before."""

import pytest

pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from meshcore_node import emoji, ui  # noqa: E402
from meshcore_node.screen import font  # noqa: E402

DUCK = "\U0001F986"
FLAG = "\U0001F1E9\U0001F1EA"                                   # DE
FAMILY = "\U0001F468\u200d\U0001F469\u200d\U0001F467"           # man ZWJ woman ZWJ girl
KEYCAP = "1\ufe0f\u20e3"
THUMB = "\U0001F44D\U0001F3FD"                                  # thumbs up, medium skin tone
HEART = "\u2764\ufe0f"                                          # text heart asked as emoji


@pytest.fixture(autouse=True)
def fresh():
    emoji.reset()
    yield
    emoji.reset()


@pytest.mark.parametrize("text,want", [
    ("TRHL " + DUCK, [(False, "TRHL "), (True, DUCK)]),
    (DUCK + "x", [(True, DUCK), (False, "x")]),
    (FLAG, [(True, FLAG)]),
    (FLAG + FLAG, [(True, FLAG), (True, FLAG)]),
    ("a" + FAMILY + "b", [(False, "a"), (True, FAMILY), (False, "b")]),
    (KEYCAP, [(True, KEYCAP)]),
    ("1", [(False, "1")]),
    ("v1.2 #3", [(False, "v1.2 #3")]),
    (THUMB, [(True, THUMB)]),
    (HEART, [(True, HEART)]),
    ("\u2764", [(False, "\u2764")]),                            # a text heart stays text
    (DUCK + DUCK, [(True, DUCK), (True, DUCK)]),
    ("", []),
])
def test_split(text, want):
    got = emoji.split(text)
    assert got == want
    assert "".join(p for _, p in got) == text


def test_a_lone_regional_indicator_is_one_cluster():
    assert emoji.split("\U0001F1E9x") == [(True, "\U0001F1E9"), (False, "x")]


def test_plain_text_has_no_emoji():
    for t in ("TRHL-Zero 2", "Zoë", "日本語", "12 3 # *", ""):
        assert not emoji.has_emoji(t)


def _draw():
    img = Image.new("RGB", (320, 60), (0, 0, 0))
    return img, ImageDraw.Draw(img)


def stand_in(monkeypatch, drawn=None):
    def glyph(cluster, height):
        if drawn is not None:
            drawn.append((cluster, height))
        return Image.new("RGBA", (height, height), (255, 200, 0, 255))
    monkeypatch.setattr(emoji, "glyph", glyph)


def test_plain_text_width_and_drawing_are_what_they_were(monkeypatch):
    stand_in(monkeypatch)
    f = font(15)
    img1, d1 = _draw()
    img2, d2 = _draw()
    assert emoji.width(d1, "TRHL-Zero 2", f) == d1.textlength("TRHL-Zero 2", font=f)
    emoji.draw(d1, (10, 30), "TRHL-Zero 2", f, (255, 255, 255), "lm")
    d2.text((10, 30), "TRHL-Zero 2", font=f, fill=(255, 255, 255), anchor="lm")
    assert img1.tobytes() == img2.tobytes()
    assert emoji.fit(d1, "TRHL-Zero 2", f, 300) == "TRHL-Zero 2"


def test_emoji_is_drawn_at_the_text_height_beside_the_name(monkeypatch):
    drawn = []
    stand_in(monkeypatch, drawn)
    f = font(15)
    img, d = _draw()
    emoji.draw(d, (10, 30), "TRHL " + DUCK, f, (255, 255, 255), "lm")
    assert set(drawn) == {(DUCK, emoji.height_for(f))}
    h = emoji.height_for(f)
    box = img.getbbox()
    assert box is not None and box[2] <= 10 + emoji.width(d, "TRHL " + DUCK, f) + 1
    # the stand-in's colour is in the picture, at the right of the text
    assert img.getpixel((int(10 + d.textlength("TRHL ", font=f) + h // 2), 30)) == (255, 200, 0)


def test_width_counts_the_emoji(monkeypatch):
    stand_in(monkeypatch)
    f = font(15)
    _, d = _draw()
    h = emoji.height_for(f)
    assert emoji.width(d, DUCK, f) == h + 1
    assert emoji.width(d, "ab" + DUCK, f) == d.textlength("ab", font=f) + h + 1
    assert emoji.width(d, FAMILY, f) == h + 1                  # one cluster, one glyph


def test_anchors_keep_the_text_inside_its_box(monkeypatch):
    stand_in(monkeypatch)
    f = font(15)
    for anchor, x in (("lm", 10), ("mm", 160), ("rm", 310)):
        img, d = _draw()
        emoji.draw(d, (x, 30), "name " + DUCK, f, (255, 255, 255), anchor)
        l, t, r, b = img.getbbox()
        assert l >= 0 and r <= 320 and t >= 0 and b <= 60
    img, d = _draw()
    w = emoji.width(d, "name " + DUCK, f)
    emoji.draw(d, (160, 30), "name " + DUCK, f, (255, 255, 255), "mm")
    l, _, r, _ = img.getbbox()
    assert abs((l + r) / 2 - 160) < 3 and abs((r - l) - w) < 4


def test_fit_never_cuts_inside_a_cluster(monkeypatch):
    stand_in(monkeypatch)
    f = font(15)
    _, d = _draw()
    text = "name " + FAMILY + FAMILY
    for maxw in range(20, int(emoji.width(d, text, f))):
        cut = emoji.fit(d, text, f, maxw)
        assert emoji.width(d, cut, f) <= maxw
        body = cut[:-1] if cut.endswith("\u2026") else cut
        assert all(p in ("", FAMILY) or not e for e, p in emoji.split(body))
        assert body.count("\u200d") % 2 == 0                    # no half family


def test_missing_font_gives_the_box(monkeypatch, tmp_path):
    monkeypatch.setenv("MCN_EMOJI_FONT", str(tmp_path / "nothing.ttf"))
    emoji.reset()
    assert not emoji.available()
    f = font(15)
    img, d = _draw()
    assert emoji.width(d, DUCK, f) == d.textlength(emoji.BOX, font=f)
    emoji.draw(d, (10, 30), DUCK, f, (255, 255, 255), "lm")
    ref, d2 = _draw()
    d2.text((10, 30), emoji.BOX, font=f, fill=(255, 255, 255), anchor="lm")
    assert img.tobytes() == ref.tobytes()
    # and the page helpers behave as they did before the font existed
    assert ui.clean("TRHL " + DUCK) == "TRHL"
    assert ui.boxed("a" + DUCK) == "a\u25a1"


def test_a_glyph_the_font_cannot_draw_gives_the_box(monkeypatch):
    monkeypatch.setattr(emoji, "glyph", lambda cluster, height: None)
    f = font(15)
    img, d = _draw()
    emoji.draw(d, (10, 30), "a" + DUCK, f, (255, 255, 255), "lm")
    assert img.getbbox() is not None
    assert emoji.width(d, DUCK, f) == d.textlength(emoji.BOX, font=f)


def test_clean_keeps_emoji_when_the_font_is_there(monkeypatch):
    monkeypatch.setattr(emoji, "available", lambda: True)
    assert ui.clean(" TRHL " + DUCK + " ") == "TRHL " + DUCK
    assert ui.boxed("a" + DUCK) == "a" + DUCK


def test_the_glyph_cache_is_keyed_by_cluster_and_height(monkeypatch):
    calls = []

    class F:
        def getlength(self, c):
            calls.append(c)
            raise ValueError("cannot draw")
    monkeypatch.setattr(emoji, "_emoji_font", lambda: F())
    # F cannot draw, so the result is None, and None is cached too
    emoji.glyph(DUCK, 18)
    emoji.glyph(DUCK, 18)
    assert calls == [DUCK]
    emoji.glyph(DUCK, 12)
    assert calls == [DUCK, DUCK]


def test_the_entry_page_shows_an_emoji_in_the_name(monkeypatch):
    drawn = []
    stand_in(monkeypatch, drawn)
    monkeypatch.setattr(emoji, "available", lambda: True)
    page = ui.EntryPage("Name", "The name", None, lambda t: None, initial="Zero " + DUCK, max_bytes=31)
    img = Image.new("RGB", (320, 170))
    page.draw(None, ImageDraw.Draw(img))
    assert (DUCK, emoji.height_for(font(16))) in drawn


def test_slide_draws_emoji_in_a_long_name(monkeypatch):
    drawn = []
    stand_in(monkeypatch, drawn)
    img = Image.new("RGB", (320, 170))
    d = ImageDraw.Draw(img)
    ui.slide(d, (8, 35), "a very long node name indeed " + DUCK, font(17, True), 100, (255, 255, 255), 0.0)
    assert any(c == DUCK for c, _ in drawn)
