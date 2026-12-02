"""An artist's profile: a bio, links, a banner and an avatar, and whether the
artist is the owner's own work. Editors and admins write it
(PUT /api/artists/<id>/profile); everyone who can see the artist reads it with
the artist page (ArtistService.overview).

The banner and avatar are two of the artist's own pictures, served by
/api/artist/<slug>/banner and /avatar. A profile shows its pictures even where
the gallery doesn't: a picture tagged `banner` is chrome in the grid and
usually the artist's real banner. It never shows one kept from viewers to a
viewer, and shows nothing at all to a viewer who can't see the artist.
"""

from __future__ import annotations

from urllib.parse import quote, urlsplit

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ImageRecord
from .post_writing import render_body
from .visibility import image_visible

MAX_BIO = 4000
MAX_LINKS = 10
MAX_LINK_LABEL = 40
MAX_LINK_URL = 500
PICTURES = ("banner", "avatar")


class ProfileError(ValueError):
    """A profile that can't be saved. The message is the API's error code."""


def clean_links(raw) -> list[dict]:
    """Links as `[{label, url}]`: http or https addresses only, each label
    trimmed (an empty one shows the address's host)."""
    if not isinstance(raw, list):
        raise ProfileError("links_not_a_list")
    if len(raw) > MAX_LINKS:
        raise ProfileError("too_many_links")
    links = []
    for item in raw:
        if not isinstance(item, dict):
            raise ProfileError("bad_link")
        url = str(item.get("url") or "").strip()
        label = " ".join(str(item.get("label") or "").split())
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https") or not parts.netloc
            or len(url) > MAX_LINK_URL or any(c.isspace() for c in url)
        ):
            raise ProfileError("bad_link_url")
        if len(label) > MAX_LINK_LABEL:
            raise ProfileError("link_label_too_long")
        links.append({"label": label, "url": url})
    return links


async def _choice(session: AsyncSession, artist: Artist, image_id) -> int | None:
    """A banner or avatar choice: none, or one of the artist's still pictures
    that isn't kept from viewers."""
    if image_id is None:
        return None
    if not isinstance(image_id, int) or isinstance(image_id, bool):
        raise ProfileError("bad_picture")
    img = await session.get(ImageRecord, image_id)
    if img is None or img.artist_id != artist.id:
        raise ProfileError("not_this_artists_picture")
    if not (img.mime or "").startswith("image/"):
        raise ProfileError("not_a_still_picture")
    if img.kept_from_viewers:
        raise ProfileError("kept_from_viewers")
    return img.id


async def save(session: AsyncSession, artist: Artist, body: dict) -> None:
    """Change the profile fields `body` names; the others stay as they are."""
    if "bio" in body:
        bio = body["bio"]
        if not isinstance(bio, str):
            raise ProfileError("bad_bio")
        bio = bio.replace("\x00", "").strip()
        if len(bio) > MAX_BIO:
            raise ProfileError("bio_too_long")
        artist.bio = bio
    if "links" in body:
        artist.links = clean_links(body["links"])
    for which in PICTURES:
        key = f"{which}_image_id"
        if key in body:
            setattr(artist, key, await _choice(session, artist, body[key]))
    if "own_work" in body:
        if not isinstance(body["own_work"], bool):
            raise ProfileError("bad_own_work")
        artist.own_work = body["own_work"]
    await session.flush()


async def artist_seen(session: AsyncSession, artist_id: int, viewer: int | None) -> bool:
    """Whether `viewer` can see the artist: one of its pictures reaches them.
    None is an editor or admin, who sees every artist."""
    if viewer is None:
        return True
    return bool((await session.execute(select(exists().where(
        ImageRecord.artist_id == artist_id, image_visible(viewer),
    )))).scalar())


def _usable(img, artist_id: int, viewer: int | None) -> bool:
    """Whether a chosen picture may stand on the profile for `viewer`: still
    the artist's, a still picture, and (to a viewer) not kept from viewers."""
    return (
        img is not None and img.artist_id == artist_id
        and (img.mime or "").startswith("image/")
        and (viewer is None or not img.kept_from_viewers)
    )


def picture_url(slug: str, which: str, image_id: int) -> str:
    return f"/api/artist/{quote(slug, safe='')}/{which}?v={image_id}"


async def picture(
    session: AsyncSession, artist: Artist, which: str, viewer: int | None,
    *, seen: bool | None = None,
) -> ImageRecord | None:
    """The artist's banner or avatar as `viewer` may have it, or None. `seen`
    is whether the viewer can see the artist, when the caller already knows."""
    image_id = getattr(artist, f"{which}_image_id")
    if image_id is None:
        return None
    img = await session.get(ImageRecord, image_id)
    if not _usable(img, artist.id, viewer):
        return None
    if viewer is not None and seen is None:
        seen = await artist_seen(session, artist.id, viewer)
    return img if viewer is None or seen else None


async def avatar_urls(
    session: AsyncSession, artists: list[tuple[int, str, int | None]], viewer: int | None,
) -> dict[int, str]:
    """artist id -> avatar address, for a list of `(id, slug, avatar_image_id)`
    that `viewer` can already see (artist cards). One query for the lot."""
    wanted = {image_id: (aid, slug) for aid, slug, image_id in artists if image_id}
    if not wanted:
        return {}
    rows = (await session.execute(
        select(
            ImageRecord.id, ImageRecord.artist_id, ImageRecord.mime,
            ImageRecord.kept_from_viewers,
        ).where(ImageRecord.id.in_(list(wanted)))
    )).all()
    return {
        wanted[img.id][0]: picture_url(wanted[img.id][1], "avatar", img.id)
        for img in rows if _usable(img, wanted[img.id][0], viewer)
    }


async def profile(
    session: AsyncSession, artist: Artist, viewer: int | None, *, seen: bool | None = None,
) -> dict:
    """The profile as the artist page shows it to `viewer`. Picture addresses
    carry the picture's id, so a new choice isn't hidden by the browser's copy
    of the old one."""
    body = {
        "bio": artist.bio,
        "bio_html": render_body(artist.bio),
        "links": artist.links or [],
        "own_work": artist.own_work,
    }
    for which in PICTURES:
        img = await picture(session, artist, which, viewer, seen=seen)
        body[f"{which}_url"] = picture_url(artist.slug, which, img.id) if img else None
        if viewer is None:
            body[f"{which}_image_id"] = getattr(artist, f"{which}_image_id")
    return body


def fill_from(keep: Artist, gone: Artist) -> None:
    """Merging `gone` into `keep`: each profile field `keep` leaves empty
    takes `gone`'s. Both artists' pictures are `keep`'s after a merge."""
    if not keep.bio and gone.bio:
        keep.bio = gone.bio
    if not keep.links and gone.links:
        keep.links = gone.links
    for which in PICTURES:
        key = f"{which}_image_id"
        if getattr(keep, key) is None and getattr(gone, key) is not None:
            setattr(keep, key, getattr(gone, key))
    keep.own_work = keep.own_work or gone.own_work
