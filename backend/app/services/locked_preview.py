"""The blurred copy of a locked series page: what a reader sees of a page
they haven't been given yet (services/series_service.py, "locked pages").

It is made from the picture's thumbnail, shrunk to `SMALL_PX` across and
enlarged again with a heavy blur, so colours and rough shapes show and
nothing can be read or recognised. The blur is in the file itself: the real
picture never reaches the reader's browser, where a CSS blur could be turned
off.

Copies are kept under LOCKED_DIR, named by the picture's sha256, so each is
made once; a picture whose file changes has a new sha256 and so a new copy.
That folder is not served directly: a copy is only sent by the series route
that checks the page is locked for the asker.
"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageFilter

from ..locations import LOCKED_DIR, THUMBS_DIR
from .gallery_service import thumbnail_relpath

# Across, in pixels, of the version every copy is made from: few enough
# that a face, a word or a signature can't survive it.
SMALL_PX = 16
# The size the copy is sent at, and the most a very tall page may reach.
OUT_PX = 320
OUT_MAX_HEIGHT = 1600
BLUR_RADIUS = 8
JPEG_QUALITY = 70


def _make(thumb: Path, dest: Path) -> None:
    with Image.open(thumb) as im:
        im = im.convert("RGB")
        w, h = im.size
        small = im.resize((SMALL_PX, max(1, round(h * SMALL_PX / w))), Image.Resampling.BOX)
    out_h = min(OUT_MAX_HEIGHT, max(1, round(h * OUT_PX / w)))
    big = small.resize((OUT_PX, out_h), Image.Resampling.BICUBIC)
    big = big.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{os.getpid()}.tmp")
    big.save(tmp, "JPEG", quality=JPEG_QUALITY)
    os.replace(tmp, dest)


def blurred_copy(sha256_hex: str, thumbnail_path: str | None, mime: str) -> Path | None:
    """The blurred copy's file, made now if it isn't there yet. None when
    the picture has no thumbnail to make it from (the thumbnailer hasn't
    reached it) or the thumbnail can't be read."""
    dest = LOCKED_DIR / sha256_hex[:3] / f"{sha256_hex}.jpg"
    if dest.is_file():
        return dest
    thumb = THUMBS_DIR / thumbnail_relpath(thumbnail_path, sha256_hex, mime)
    if not thumb.is_file():
        return None
    try:
        _make(thumb, dest)
    except (OSError, ValueError):
        return None
    return dest
