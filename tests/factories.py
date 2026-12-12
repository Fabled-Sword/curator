"""Throwaway rows for tests: one copy of the placeholder columns.

`ImageRecord` needs a unique path and sha256 plus six NOT NULL columns no test
cares about. Fifteen modules re-typed the same builder, so a new NOT NULL column
meant fifteen separate patches. The tests that need these rows import them from
here, usually under their old local name (`make_image as _img`), so their call
sites did not change.

Picture files work the same way: `noise_picture` and `encoded_picture` build
the bytes a test hands to code that opens pictures.
"""

import io
import random

from PIL import Image

from backend.app.models import ImageRecord, Tag, TagKind


def noise_picture(mode: str, size: tuple[int, int], seed: int = 0) -> Image.Image:
    """A picture of random pixels, the same for the same seed. It compresses
    about as badly as a picture can, so its file size follows its pixel count."""
    data = random.Random(seed).randbytes(size[0] * size[1] * len(mode))
    return Image.frombytes(mode, size, data)


def encoded_picture(img: Image.Image, fmt: str, **kw) -> bytes:
    """`img` saved as a `fmt` file (PNG, JPEG, GIF…), as bytes."""
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def image_row(sha: str, emb=None, **overrides) -> ImageRecord:
    """An unsaved ImageRecord keyed by `sha`; `emb` is its SigLIP embedding."""
    fields = {
        "path": f"/media/content/{sha}.jpg", "sha256": sha, "size_bytes": 1,
        "mime": "image/jpeg", "width": 1, "height": 1,
        "origin": "imported_filesystem", "integrity_status": "unknown",
    }
    if emb is not None:
        fields["siglip_embedding"] = emb
    fields.update(overrides)
    return ImageRecord(**fields)


def make_image(db, sha: str, emb=None, **overrides) -> ImageRecord:
    """image_row, added and flushed on a sync session."""
    img = image_row(sha, emb, **overrides)
    db.add(img)
    db.flush()
    return img


async def make_image_async(db, sha: str, emb=None, **overrides) -> ImageRecord:
    """image_row, added and flushed on an async session."""
    img = image_row(sha, emb, **overrides)
    db.add(img)
    await db.flush()
    return img


def make_tag(db, name: str, **overrides) -> Tag:
    """A general tag, added and flushed on a sync session."""
    tag = Tag(**{"name": name, "kind": TagKind.general, **overrides})
    db.add(tag)
    db.flush()
    return tag


async def agent_headers(client) -> dict:
    """Request headers carrying a fresh GPU agent token, for tests that call
    the agent's /api/gpu/jobs/* endpoints."""
    token = (await (await client.post("/api/gpu/token/rotate")).get_json())["token"]
    return {"Authorization": f"Bearer {token}"}
