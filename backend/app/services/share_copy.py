"""Share copies: a picture prepared for sending to someone else.

A share copy is what "Save for sharing" hands the browser. It differs from the
original download in three ways:

- **A readable name**, "Artist – Post title – 02.jpg", built from the picture's
  artist, its post's title and its place in that post, instead of the library's
  hash-suffixed file name.
- **Under a size cap** (the `share_max_mb` setting, 10 MB by default, which is
  Discord's upload limit without Nitro). A copy over the cap is re-encoded at a
  lower quality, then scaled down until it fits.
- **No metadata.** EXIF (camera, GPS, editing software), XMP, text chunks and
  the colour profile are dropped. Pixels are converted to sRGB first, and EXIF
  rotation is applied first, so the copy looks the same as the original without
  them.

Format: a lossless original (PNG, GIF, BMP, TIFF) stays PNG while that fits
the cap; otherwise the copy is JPEG, or WebP when the picture uses
transparency, since JPEG has no alpha channel. A WebP original stays WebP.

Videos and animated pictures keep their original bytes and only get the
readable name: re-encoding them takes minutes, not the second a picture takes.

The rendering here is pure (bytes in, bytes out) so the route can run it in a
worker thread.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageCms, ImageOps

# Megabytes are decimal here (1 MB = 1,000,000 bytes), which keeps a copy under
# a chat service's limit whether that service counts in MB or MiB.
BYTES_PER_MB = 1_000_000

# Pictures in one zip. Each copy is rendered on request, so the cap bounds how
# long one zip request holds a worker.
MAX_ZIP_IMAGES = 100

_LOSSY_QUALITIES = (92, 85, 78)
_DOWNSCALE_QUALITY = 85
_MAX_DOWNSCALES = 8
# A picture is never scaled below this on its longer side; a copy that still
# doesn't fit at this size is returned anyway, as the smallest that was tried.
_MIN_LONG_SIDE = 64

_LOSSLESS_FORMATS = {"PNG", "GIF", "BMP", "TIFF"}
_EXT_FOR_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
_MIME_FOR_FORMAT = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}

# Characters no common file system accepts in a name, plus control characters.
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_SPACES = re.compile(r"\s+")
_NAME_MAX = 120


@dataclass(frozen=True)
class ShareCopy:
    data: bytes
    ext: str      # with the dot, e.g. ".jpg"
    mime: str


def _clean(part: str | None) -> str:
    if not part:
        return ""
    text = _FORBIDDEN.sub(" ", part)
    return _SPACES.sub(" ", text).strip(" .")


def share_stem(
    artist: str | None, title: str | None, page: int | None, image_id: int,
) -> str:
    """The share copy's file name without its extension.

    "Artist – Title – 02". The page number appears only for a post with more
    than one picture (`page` is None otherwise). With no title the image id
    stands in for it, so two untitled pictures by one artist get different
    names. The name is capped at 120 characters, cut from the title."""
    artist_part = _clean(artist)
    title_part = _clean(title)
    page_part = f"{page:02d}" if page is not None else ""
    if not title_part and not page_part:
        title_part = str(image_id)
    fixed = [p for p in (artist_part, page_part) if p]
    room = _NAME_MAX - sum(len(p) + 3 for p in fixed)
    if title_part and room > 0:
        title_part = title_part[:room].rstrip(" .")
    parts = [p for p in (artist_part, title_part, page_part) if p]
    return " – ".join(parts) or f"curator-{image_id}"


def content_disposition(filename: str) -> str:
    """An `attachment` Content-Disposition carrying a UTF-8 file name.

    `filename*` (RFC 6266) carries the real name, dashes and non-Latin titles
    included. The plain `filename` is an ASCII fallback for clients that don't
    read `filename*`."""
    fallback = filename.encode("ascii", "replace").decode().replace("?", "_")
    fallback = fallback.replace('"', "_").replace("\\", "_")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


def _uses_alpha(img: Image.Image) -> bool:
    if img.mode not in ("RGBA", "LA", "PA"):
        return False
    lo, _hi = img.getchannel("A").getextrema()
    return lo < 255


def _to_srgb(img: Image.Image) -> Image.Image:
    """Convert to sRGB using the embedded colour profile, when there is one.
    A profile or mode Pillow can't transform leaves the pixels as they are."""
    icc = img.info.get("icc_profile")
    if not icc:
        return img
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst = ImageCms.createProfile("sRGB")
        mode = "RGBA" if img.mode in ("RGBA", "LA", "PA") else "RGB"
        return ImageCms.profileToProfile(img, src, dst, outputMode=mode)
    except (ImageCms.PyCMSError, OSError, ValueError):
        return img


def _prepare(img: Image.Image) -> tuple[Image.Image, bool]:
    """Rotate per EXIF, convert to sRGB, and copy the pixels into a fresh image
    that carries no metadata. Returns the image and whether it uses alpha."""
    img = ImageOps.exif_transpose(img)
    img = _to_srgb(img)
    if img.mode == "P":
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    elif img.mode not in ("RGB", "RGBA", "L", "LA"):
        img = img.convert("RGB")
    alpha = _uses_alpha(img)
    mode = "RGBA" if alpha else ("L" if img.mode in ("L", "LA") else "RGB")
    if img.mode != mode:
        img = img.convert(mode)
    # A new image and a paste copy pixels only: no EXIF, XMP, ICC or text
    # chunks can ride along into the encoder.
    clean = Image.new(mode, img.size)
    clean.paste(img)
    return clean, alpha


def _encode(img: Image.Image, fmt: str, quality: int | None = None) -> bytes:
    buf = io.BytesIO()
    if fmt == "PNG":
        img.save(buf, "PNG", compress_level=6)
    elif fmt == "JPEG":
        img.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    else:
        img.save(buf, "WEBP", quality=quality, method=4)
    return buf.getvalue()


def _scaled(img: Image.Image, factor: float) -> Image.Image:
    w, h = img.size
    factor = max(factor, min(1.0, _MIN_LONG_SIDE / max(w, h)))
    size = (max(1, round(w * factor)), max(1, round(h * factor)))
    return img.resize(size, Image.Resampling.LANCZOS)


def render_share_copy(data: bytes, max_bytes: int) -> ShareCopy | None:
    """The share copy of a still picture, or None for one this doesn't render
    (animated, or not a picture Pillow can open); the caller then sends the
    original bytes under the readable name."""
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    if getattr(src, "is_animated", False):
        return None
    src_format = (src.format or "").upper()
    img, alpha = _prepare(src)

    # Lossless stays lossless while it fits. Only tried when the original is
    # near the cap: a PNG several times over it won't come in under it by
    # re-compressing, and encoding a large PNG costs seconds.
    if src_format in _LOSSLESS_FORMATS and len(data) <= max_bytes * 1.5:
        out = _encode(img, "PNG")
        if len(out) <= max_bytes:
            return ShareCopy(out, ".png", "image/png")

    fmt = "WEBP" if alpha or src_format == "WEBP" else "JPEG"
    if fmt == "JPEG" and img.mode == "L":
        img = img.convert("RGB")
    out = b""
    for q in _LOSSY_QUALITIES:
        out = _encode(img, fmt, q)
        if len(out) <= max_bytes:
            return ShareCopy(out, _EXT_FOR_FORMAT[fmt], _MIME_FOR_FORMAT[fmt])

    # Still over: scale down. Encoded size grows roughly with pixel count, so
    # the side shrinks by the square root of how far over the cap it is, with
    # a margin so most pictures fit on the first try.
    current = img
    for _ in range(_MAX_DOWNSCALES):
        factor = math.sqrt(max_bytes / len(out)) * 0.9
        smaller = _scaled(current, factor)
        if smaller.size == current.size:
            break
        current = smaller
        out = _encode(current, fmt, _DOWNSCALE_QUALITY)
        if len(out) <= max_bytes:
            break
    return ShareCopy(out, _EXT_FOR_FORMAT[fmt], _MIME_FOR_FORMAT[fmt])


def original_ext(path: str) -> str:
    return Path(path).suffix.lower()


def unique_name(name: str, taken: set[str]) -> str:
    """`name`, or "stem (2).ext", "stem (3).ext"… when a zip already holds it."""
    if name not in taken:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n = 2
    while True:
        candidate = f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})"
        if candidate not in taken:
            return candidate
        n += 1


class ZipStream:
    """A write-only file object that zipfile writes into and the route drains.

    zipfile writes a non-seekable target in streaming mode (sizes in a data
    descriptor after each file), so the zip goes out one file at a time and
    only the file being added is held in memory."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, b: bytes) -> int:
        self._chunks.append(bytes(b))
        return len(b)

    def flush(self) -> None:
        pass

    def drain(self) -> bytes:
        out = b"".join(self._chunks)
        self._chunks.clear()
        return out


def open_zip(stream: ZipStream) -> zipfile.ZipFile:
    # Stored, not deflated: pictures are already compressed, and deflating
    # them again costs CPU for a percent or two.
    return zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED)
