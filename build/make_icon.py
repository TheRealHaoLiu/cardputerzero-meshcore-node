#!/usr/bin/env python3
"""Draw the app icon: three mesh nodes and links.

No argument: assets/icon.png (100x100, the launcher's tile size).
With a size, e.g. `make_icon.py 256`: assets/store-icon-<size>.png (the store wants 128 to 512).
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

S = 400  # draw large, scale down for smooth edges
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((8, 8, S - 8, S - 8), 80, fill=(18, 22, 30, 255))
nodes = [(120, 280), (280, 280), (200, 130)]
for a in nodes:
    for b in nodes:
        if a < b:
            d.line((a, b), fill=(70, 160, 255, 255), width=22)
for x, y in nodes:
    d.ellipse((x - 40, y - 40, x + 40, y + 40), fill=(70, 160, 255, 255))
    d.ellipse((x - 18, y - 18, x + 18, y + 18), fill=(18, 22, 30, 255))
size = int(sys.argv[1]) if len(sys.argv) > 1 else 100
name = "icon.png" if size == 100 and len(sys.argv) == 1 else f"store-icon-{size}.png"
out = Path(__file__).resolve().parent.parent / "assets" / name
img.resize((size, size), Image.LANCZOS).save(out)
print(out)
