"""Find a picture you already have: an outside picture is compared with the
library, and nothing of it is kept.

Three answers, each only from pictures the account can see:

- **The same file**: a library picture with the same SHA-256.
- **Near copies**: pictures whose perceptual hash is within `NEAR_BITS` of
  the dropped one's (out of 256), closest first. That finds a resized or
  re-saved copy, or one with a small edit. It is the importer's hash, but not
  the importer's threshold: importing merges what it finds and is kept strict
  (MLSettings.phash_threshold), where a lookup only shows what it finds.
- **Looks like**: the closest pictures by SigLIP embedding, the same ranking
  as search by description with the dropped picture's own vector. The caller
  supplies the vector (services/ml/text_encoder.encode_image), since that
  needs the search model.

Nothing of the file is kept once the request is answered: it is never
imported, and no hash or vector of it is stored.
"""

from __future__ import annotations

import hashlib
import io

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord
from ..utils.phash import compute_phash, hamming, hash_bits
from . import visibility
from .gallery_service import thumbnail_url

# Bits of the 256-bit perceptual hash two pictures may differ in and still be
# shown as near copies. A resized or recompressed copy differs in a handful;
# unrelated pictures in around half of them.
NEAR_BITS = 24
NEAR_LIMIT = 12


def _picture_json(rec, **extra) -> dict:
    return {
        "id": rec.id,
        "thumbnail_url": thumbnail_url(rec.thumbnail_path, rec.sha256, rec.mime),
        "width": rec.width,
        "height": rec.height,
        "mime": rec.mime,
        **extra,
    }


def read_picture(data: bytes) -> tuple[str | None, int | None, int | None]:
    """(perceptual hash, width, height) of the picture in `data`, or Nones
    when it isn't a picture Pillow can read (a video, say)."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            return compute_phash(im), width, height
    except (UnidentifiedImageError, OSError, ValueError):
        return None, None, None


class PictureLookup:
    def __init__(self, session: AsyncSession, viewer: int | None):
        self.session = session
        self.viewer = viewer

    async def exact(self, data: bytes) -> list[dict]:
        digest = hashlib.sha256(data).hexdigest()
        rows = (await self.session.execute(
            select(
                ImageRecord.id, ImageRecord.thumbnail_path, ImageRecord.sha256,
                ImageRecord.mime, ImageRecord.width, ImageRecord.height,
            ).where(ImageRecord.sha256 == digest, visibility.seen(self.viewer))
        )).all()
        return [_picture_json(r) for r in rows]

    async def near(self, phash_hex: str | None, *, exclude: set[int]) -> list[dict]:
        """Near copies by perceptual hash, closest first. Compares parsed
        integers, as the importer does, which keeps a pass over the library
        to tens of milliseconds."""
        bits = hash_bits(phash_hex)
        if bits is None:
            return []
        rows = (await self.session.execute(
            select(
                ImageRecord.id, ImageRecord.phash, ImageRecord.thumbnail_path,
                ImageRecord.sha256, ImageRecord.mime, ImageRecord.width, ImageRecord.height,
            ).where(ImageRecord.phash.is_not(None), visibility.seen(self.viewer))
        )).all()
        found = []
        for r in rows:
            # A hash of another length can't be compared (see utils/phash.py).
            if r.id in exclude or len(r.phash) != len(phash_hex):
                continue
            dist = hamming(bits, hash_bits(r.phash))
            if dist is not None and dist <= NEAR_BITS:
                found.append((dist, r.id, r))
        found.sort(key=lambda f: (f[0], f[1]))
        return [_picture_json(r, distance=d) for d, _id, r in found[:NEAR_LIMIT]]
