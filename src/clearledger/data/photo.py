"""Make a picture of an invoice that looks like a phone photo of paper.

For trying photo upload without a printer, and for testing it at different qualities.
"""

from __future__ import annotations

import io
import random
import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont

CELL_W, LINE_H, FONT_SIZE, MARGIN = 13, 34, 22, 80


def photo_of(
    text: str, *, tilt: float = 1.5, blur: float = 0.6, noise: int = 12, shadow: float = 0.25
) -> bytes:
    lines = text.splitlines()
    width = max(len(line) for line in lines) * CELL_W + 2 * MARGIN
    page = Image.new("L", (width, len(lines) * LINE_H + 2 * MARGIN), 250)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(FONT_SIZE)
    for row, line in enumerate(lines):
        for word in re.finditer(r"\S+(?: \S+)*", line):  # keeps the columns where they were
            draw.text((MARGIN + word.start() * CELL_W, MARGIN + row * LINE_H), word[0], 25, font)
    page = page.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=205)
    if shadow:
        light = Image.linear_gradient("L").rotate(90).resize(page.size)
        darker = page.point(lambda v: int(v * (1 - shadow)))
        page = Image.composite(page, darker, light)
    if noise:
        rng = random.Random(7)  # noqa: S311 - paper grain
        grain = Image.frombytes("L", (256, 256), rng.randbytes(65536)).resize(page.size)
        page = Image.blend(page, grain, noise / 255)
    page = page.filter(ImageFilter.GaussianBlur(blur))
    out = io.BytesIO()
    page.save(out, "JPEG", quality=85)
    return out.getvalue()
