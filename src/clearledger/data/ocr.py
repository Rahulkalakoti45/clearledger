"""Read the text on a photo or scan with Tesseract, and say how sure we are of each word.

Tesseract is a separate program (the Docker image includes it). Without it, uploads of text
and ordinary PDFs still work and photos are refused with a clear message.
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess  # noqa: S404 - fixed command, see _read
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
from pypdf import PdfReader

FORMATS = ("JPEG", "PNG", "WEBP")
MAX_PIXELS = 40_000_000  # a 5 MB file can unpack to gigabytes; checked before decoding
LONG_EDGE = 2200  # enough for small print; more only costs time
MAX_SCANNED_PAGES = 3
TIMEOUT_S = 90


class ScanError(ValueError):
    """The picture cannot be read. The message is written for the person who uploaded it."""


@dataclass
class Scan:
    text: str
    confidence: dict[str, float] = field(default_factory=dict)  # word -> 0..100, the worst seen

    def sure_of(self, value: str, *, at_least: float = 80.0) -> bool:
        """Every word of `value` was read, and read clearly."""
        parts = value.split()
        return bool(parts) and all(self.confidence.get(p, 0.0) >= at_least for p in parts)


def available() -> bool:
    return shutil.which("tesseract") is not None


def is_image(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP"


def read_image(data: bytes) -> Scan:
    return _read(_open(data))


def read_scanned_pdf(data: bytes) -> Scan:
    """A scanned PDF is a picture per page: read the largest picture of each."""
    pages = PdfReader(io.BytesIO(data)).pages
    if len(pages) > MAX_SCANNED_PAGES:
        raise ScanError(f"A scanned invoice may have at most {MAX_SCANNED_PAGES} pages.")
    scans = []
    for page in pages:
        pictures = [i.data for i in page.images if i.data]
        if pictures:
            scans.append(read_image(max(pictures, key=len)))
    if not scans:
        raise ScanError("There is no text or picture in this PDF.")
    merged: dict[str, float] = {}
    for scan in scans:
        for word, sure in scan.confidence.items():
            merged[word] = min(sure, merged.get(word, 100.0))
    return Scan("\n".join(s.text for s in scans), merged)


def _open(data: bytes) -> Image.Image:
    try:
        picture = Image.open(io.BytesIO(data), formats=FORMATS)
        if picture.width * picture.height > MAX_PIXELS:
            raise ScanError("This picture is too large. Please send a smaller one.")
        # Phones store "rotate me" instead of rotating.
        return _on_white(ImageOps.exif_transpose(picture)).convert("L")
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as err:
        raise ScanError("This picture is damaged or not a JPEG, PNG or WebP.") from err


def _on_white(picture: Image.Image) -> Image.Image:
    """A see-through background would otherwise turn black, and black print with it."""
    if not picture.has_transparency_data:
        return picture
    layer = picture.convert("RGBA")
    return Image.alpha_composite(Image.new("RGBA", layer.size, "white"), layer)


def _read(image: Image.Image) -> Scan:
    if not available():
        raise ScanError("Reading photos is not set up on this computer. Please upload a PDF.")
    image = ImageOps.invert(without_rules(straighten(only_ink(_resize(image)))))
    png = io.BytesIO()
    image.save(png, "PNG", compress_level=1)
    command = ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"]
    try:
        done = subprocess.run(  # noqa: S603 - fixed command, the picture goes in as data
            command,
            input=png.getvalue(),
            capture_output=True,
            timeout=TIMEOUT_S,
            check=True,
            env=os.environ | {"OMP_THREAD_LIMIT": "1"},
        )
    except subprocess.TimeoutExpired as err:
        raise ScanError("Reading this picture took too long. Please try a clearer one.") from err
    except (subprocess.CalledProcessError, OSError) as err:
        raise ScanError("This picture could not be read. Please try another one.") from err
    return parse_tsv(done.stdout.decode("utf-8", "replace"))


def parse_tsv(tsv: str) -> Scan:
    """Tesseract's word table, back into lines of text."""
    lines: dict[tuple[str, ...], list[str]] = {}
    confidence: dict[str, float] = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (row.get("text") or "").strip()
        if not word:
            continue
        key = (row["page_num"], row["block_num"], row["par_num"], row["line_num"])
        lines.setdefault(key, []).append(word)
        confidence[word] = min(float(row["conf"]), confidence.get(word, 100.0))
    return Scan("\n".join(" ".join(words) for words in lines.values()), confidence)


def _resize(image: Image.Image) -> Image.Image:
    scale = LONG_EDGE / max(image.size)
    if 1 <= scale <= 1.3:
        return image
    factor = min(scale, 2.0)  # shrink big photos, enlarge small ones
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    return image.resize(size, Image.Resampling.LANCZOS)


def only_ink(image: Image.Image) -> Image.Image:
    """White print on black, with the paper, its shadows and the photo's edges removed.

    The paper is what stays when dark strokes are wiped out: shrink the picture, take the
    brightest spot around each point, and smooth. Ink is how much darker a point is.
    """
    small = image.resize(
        (max(1, image.width // 8), max(1, image.height // 8)), Image.Resampling.BOX
    )
    paper = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(4))
    paper = paper.resize(image.size, Image.Resampling.BICUBIC)
    ink = ImageChops.subtract(paper, image.filter(ImageFilter.GaussianBlur(0.8)))
    darkest = max(ImageStat.Stat(ink).extrema[0][1], 1)
    floor = 0.25 * darkest  # grain is faint next to print
    return ink.point(lambda v: min(255, max(0, int((v - floor) * 255 / (0.55 * darkest)))))


def without_rules(ink: Image.Image, length: int = 64) -> Image.Image:
    """Remove the lines of printed tables, which are otherwise read as 1, | or part of a letter.

    A stretch this long that is ink from end to end is a line: no character is that tall or wide.
    Thick ones stay. They are coloured bars, often with white print on them.
    """
    for size, across in (
        ((ink.width, max(1, ink.height // length)), (1, 0)),  # upright lines
        ((max(1, ink.width // length), ink.height), (0, 1)),  # level lines
    ):
        filled = ink.resize(size, Image.Resampling.BOX).point(lambda v: 255 if v > 190 else 0)
        thin = ImageChops.subtract(filled, _thick(filled, across))
        thin = _spread(thin, across, range(-1, 2))  # the soft edges of the line
        ink = ImageChops.subtract(ink, thin.resize(ink.size, Image.Resampling.NEAREST))
    return ink


def _thick(mask: Image.Image, across: tuple[int, int], least: int = 9) -> Image.Image:
    """Only what is at least this many points thick."""
    core = mask
    for k in range(1, least):
        core = ImageChops.darker(core, ImageChops.offset(mask, -k * across[0], -k * across[1]))
    return _spread(core, across, range(least))


def _spread(mask: Image.Image, across: tuple[int, int], steps: range) -> Image.Image:
    wide = mask
    for k in steps:
        wide = ImageChops.lighter(wide, ImageChops.offset(mask, k * across[0], k * across[1]))
    return wide


def straighten(ink: Image.Image, limit: float = 8.0) -> Image.Image:
    """Undo a small tilt: when text is level, rows are either full of ink or empty."""
    small = ink.copy()
    small.thumbnail((900, 900))

    def sharpness(angle: float) -> float:
        turned = small.rotate(angle, resample=Image.Resampling.BILINEAR)
        rows = turned.resize((1, turned.height), Image.Resampling.BOX)  # mean of every row
        return ImageStat.Stat(rows).var[0]

    best = max((a / 2 for a in range(-int(limit * 2), int(limit * 2) + 1)), key=sharpness)
    if abs(best) < 0.5:
        return ink
    return ink.rotate(best, resample=Image.Resampling.BICUBIC, expand=True)
