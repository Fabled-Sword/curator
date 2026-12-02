"""Rendering a post's stored HTML body for display — sanitized, and pointing
at our own copies of the images rather than the platform's.

## One call

`render_post_body` is the whole pipeline: sanitize, then point inline images
at our own copies. Sanitizing without localizing is not a supported
operation, so it is not a reachable one. `localize_inline_images` stays
public only because a caller that already holds sanitized HTML needs it.

## Cost

`localize_inline_images` issues ZERO queries for a body with no inline
`<img>`, which is most of them — it returns before touching the session if
the body is empty, has no image tags, or has none carrying a parseable CDN
filehash or a platform file id. That early exit is why callers may run this per post in a loop
rather than needing a batched form; do not "optimize" it into one without a
measurement saying the loop is actually hot.
"""

from __future__ import annotations

from html import unescape

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord
from ..utils.html_sanitize import (
    extract_img_srcs,
    picture_uploads,
    rewrite_img_srcs,
    sanitize_post_html,
)
from ..utils.paths import filehash_from_url
from .gallery_service import image_url


async def render_post_body(
    session: AsyncSession, description: str | None, artist_id: int | None,
) -> str | None:
    """A post's body, ready to put in front of someone.

    Sanitize, then repoint inline images at local copies. Use this rather than
    calling either half on its own — see the module docstring. The pictures
    that name their platform file id are read from the raw body first, because
    sanitizing drops the attribute that carries it.
    """
    return await localize_inline_images(
        session, sanitize_post_html(description), artist_id,
        uploads=picture_uploads(description),
    )


async def localize_inline_images(
    session: AsyncSession, html: str | None, artist_id: int | None,
    *, uploads: dict[str, str] | None = None,
) -> str | None:
    """Rewrite a post body's inline `<img src=CDN>` to locally-served copies.

    Two join keys find the stored image: the CDN filehash in the src, matched
    to ImageRecord.source_filehash, and, for a picture that names its platform
    file id (`uploads`, src -> id, from `picture_uploads` on the raw body),
    that id matched to ImageRecord.source_media_id. Each match swaps the src
    to /content/<path>. Images we never captured are left as they are and keep
    hotlinking. Scoped to the post's artist so one creator's body never
    resolves to another's file.
    """
    if not html or artist_id is None:
        return html
    srcs = extract_img_srcs(html)
    if not srcs:
        return html
    uploads = uploads or {}
    # key -> the raw (as-in-HTML) src strings carrying it. A body can repeat
    # the same image; keep every raw form so each is substituted.
    by_hash: dict[str, list[str]] = {}
    by_upload: dict[str, list[str]] = {}
    for raw in srcs:
        decoded = unescape(raw)
        fh = filehash_from_url(decoded)
        if fh:
            by_hash.setdefault(fh, []).append(raw)
        upload = uploads.get(decoded.strip())
        if upload:
            by_upload.setdefault(upload, []).append(raw)
    if not by_hash and not by_upload:
        return html
    keys = []
    if by_hash:
        keys.append(ImageRecord.source_filehash.in_(list(by_hash)))
    if by_upload:
        keys.append(ImageRecord.source_media_id.in_(list(by_upload)))
    rows = (await session.execute(
        select(ImageRecord.source_filehash, ImageRecord.source_media_id, ImageRecord.path)
        .where(ImageRecord.artist_id == artist_id, or_(*keys))
        .order_by(ImageRecord.id)
    )).all()
    replace: dict[str, str] = {}
    for fh, media_id, path in rows:
        for raw in (*by_hash.get(fh, ()), *by_upload.get(media_id, ())):
            replace.setdefault(raw, image_url(path))
    return rewrite_img_srcs(html, replace)
