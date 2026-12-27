"""Turn the source artwork into app icons.

The source is a JPEG of the icon tile sitting on a grey backdrop, so it has
no transparency and its wordmark turns to mush below ~48px. This crops the
tile out, rounds and alpha-masks it, and builds a multi-resolution .ico that
uses a wordmark-free crop at the small sizes where text cannot be read.

Run: .venv\\Scripts\\python.exe dev/make_icon.py
"""
from __future__ import annotations

import struct
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "FREEIDM_Icon.jpeg"
ASSETS = ROOT / "assets"

# At 64px and below the wordmark is an unreadable smudge, so the
# mark-only crop is used there instead.
MARK_MAX = 64
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def tile_bbox(im: Image.Image, min_sat: int = 45) -> tuple[int, int, int, int]:
    """Find the icon tile by colour saturation.

    The backdrop is grey (saturation ~18 even with JPEG noise and the faint
    circles); the tile is strongly blue/purple (~104-132). Thresholding on
    saturation separates them cleanly, where a flat-colour difference does
    not.
    """
    r, g, b = im.convert("RGB").split()
    hi = ImageChops.lighter(ImageChops.lighter(r, g), b)
    lo = ImageChops.darker(ImageChops.darker(r, g), b)
    sat = ImageChops.difference(hi, lo)
    mask = sat.point(lambda v: 255 if v > min_sat else 0)
    bbox = mask.getbbox()
    if not bbox:
        raise SystemExit("could not find the icon tile in the source image")
    return bbox


def glyph_box(tile: Image.Image) -> tuple[int, int, int, int, int]:
    """Locate the winged-F mark, excluding the wordmark beneath it.

    Both the mark and the wordmark are bright against the dark tile, so they
    are found together and then split on the horizontal gap between them.
    """
    g = tile.convert("L")
    w, h = g.size
    # 110 also caught the tile's own lit edge, which inflated the box
    bright = g.point(lambda v: 255 if v > 135 else 0)
    px = bright.load()
    rows = [sum(1 for x in range(0, w, 3) if px[x, y]) for y in range(h)]
    thresh = max(rows) * 0.04

    bands, start = [], None
    for y, v in enumerate(rows):
        if v > thresh and start is None:
            start = y
        elif v <= thresh and start is not None:
            if y - start > h * 0.04:
                bands.append((start, y))
            start = None
    if start is not None:
        bands.append((start, h))
    if not bands:
        raise SystemExit("could not locate the mark inside the tile")

    top, bottom = max(bands, key=lambda b: b[1] - b[0])   # tallest = the mark
    # where the next band (the wordmark) starts - the crop must stop short
    below = [b[0] for b in bands if b[0] >= bottom]
    limit = min(below) if below else h
    cols = [sum(1 for y in range(top, bottom, 3) if px[x, y]) for x in range(w)]
    cthresh = max(cols) * 0.04
    xs = [x for x, v in enumerate(cols) if v > cthresh]
    left, right = (xs[0], xs[-1]) if xs else (0, w)
    print(f"  bands={bands} -> mark rows {top}-{bottom}, cols {left}-{right}, "
          f"wordmark starts {limit}")
    return left, top, right, bottom, limit


def rounded(im: Image.Image, radius_frac: float = 0.22) -> Image.Image:
    """Apply a rounded-rect alpha mask, supersampled so edges stay smooth."""
    size = im.size[0]
    ss = 4
    big = Image.new("L", (size * ss, size * ss), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, size * ss - 1, size * ss - 1),
        radius=int(size * ss * radius_frac), fill=255)
    mask = big.resize((size, size), Image.LANCZOS)
    out = im.convert("RGBA")
    out.putalpha(mask)
    return out


def write_ico(path: Path, images: dict[int, Image.Image]) -> None:
    """Write a multi-resolution .ico with PNG-compressed entries."""
    entries, blobs = [], []
    offset = 6 + 16 * len(images)
    for size in sorted(images):
        buf = BytesIO()
        images[size].save(buf, format="PNG")
        data = buf.getvalue()
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                                   len(data), offset))
        blobs.append(data)
        offset += len(data)
    with path.open("wb") as fh:
        fh.write(struct.pack("<HHH", 0, 1, len(images)))
        for e in entries:
            fh.write(e)
        for b in blobs:
            fh.write(b)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    src = Image.open(SRC)
    box = tile_bbox(src)
    tile = src.crop(box)
    # square it off in case the detected box is a pixel or two out
    side = min(tile.size)
    left = (tile.size[0] - side) // 2
    top = (tile.size[1] - side) // 2
    tile = tile.crop((left, top, left + side, top + side))
    print(f"source {src.size} -> tile {box} -> square {tile.size}")

    full = rounded(tile)

    # Mark only: crop a square centred on the glyph, taken from INSIDE the
    # tile so none of the tile's own rounded edge bleeds in and leaves a seam.
    s = tile.size[0]
    gl, gt, gr, gb, limit = glyph_box(tile)
    cx, cy = (gl + gr) // 2, (gt + gb) // 2
    half = int(max(gr - gl, gb - gt) * 0.62)          # glyph plus breathing room
    half = min(half, cx, cy, s - cx, s - cy)          # never reach past the tile
    half = min(half, limit - cy - int(s * 0.02))      # and never touch the wordmark
    mark = rounded(tile.crop((cx - half, cy - half, cx + half, cy + half)))

    full.resize((512, 512), Image.LANCZOS).save(ASSETS / "icon.png")
    mark.resize((512, 512), Image.LANCZOS).save(ASSETS / "icon-mark.png")

    images = {}
    for size in ICO_SIZES:
        base = mark if size <= MARK_MAX else full
        images[size] = base.resize((size, size), Image.LANCZOS)
    write_ico(ASSETS / "freeidm.ico", images)

    # favicon for the UI itself
    images[64].resize((64, 64), Image.LANCZOS).save(ROOT / "freeidm" / "ui" / "favicon.png")

    print(f"wrote {ASSETS/'icon.png'}")
    print(f"wrote {ASSETS/'icon-mark.png'}")
    print(f"wrote {ASSETS/'freeidm.ico'}  sizes={ICO_SIZES} (mark <= {MARK_MAX}px)")
    print(f"wrote {ROOT/'freeidm'/'ui'/'favicon.png'}")


if __name__ == "__main__":
    main()
