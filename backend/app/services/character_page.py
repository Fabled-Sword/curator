"""A character's page: the pictures character matching uses as its references,
who draws the character, its fandom, and how many pictures carry it.

**References** are the character's `character_prototype` rows: the figure and
head crops the matcher compares new pictures against, drawn from pictures
tagged with the character by a person (or confirmed), with that character
alone, and outside the system tags (services/ml/character_prototypes.py).
Each is shown as its picture cropped to the region it came from, so a wrong
one stands out.

**Not this character** on a reference takes the tag off that picture and
records the rejection, the same as removing the tag anywhere else. The
picture stops being a reference at once on this page (a reference is listed
only while its picture still carries the tag by a person), and the next
reference refresh drops its prototype rows, which this asks for straight
away.

**Counts** split the pictures carrying the tag into those tagged by people
(applied by hand, accepted from a suggestion, or confirmed) and those the
matcher or a concept head applied and nobody has confirmed.

Everything is what the account sees (services/visibility.py): a viewer gets
only its own pictures' references, artists and counts, and a character on
none of its pictures is not found.
"""

from __future__ import annotations

from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Artist,
    CharacterPrototype,
    ImageRecord,
    ImageRegion,
    Tag,
    TagKind,
)
from ..models.tag import image_tag
from . import visibility
from .bulk_tag_service import BulkTagService
from .gallery_service import thumbnail_url
from .ml.ccip import _positive_char_tag

# Artists listed on the page; the rest are summed as "and N more".
ARTIST_LIMIT = 24


class CharacterNotFound(LookupError):
    pass


class CharacterPage:
    def __init__(self, session: AsyncSession, viewer: int | None):
        self.session = session
        self.viewer = viewer

    async def _character(self, tag_id: int) -> Tag:
        tag = await self.session.get(Tag, tag_id)
        if tag is None or tag.kind != TagKind.character:
            raise CharacterNotFound(tag_id)
        if self.viewer is not None and not (await self.session.execute(
            select(visibility.tag_on_a_seen_picture(tag_id, self.viewer))
        )).scalar():
            raise CharacterNotFound(tag_id)
        return tag

    def _tagged(self, tag_id: int):
        """FROM image_tag JOIN image_record, the character's seen pictures."""
        return (
            select()
            .select_from(image_tag)
            .join(ImageRecord, ImageRecord.id == image_tag.c.image_record_id)
            .where(image_tag.c.tag_id == tag_id, visibility.seen(self.viewer))
        )

    async def _counts(self, tag_id: int) -> dict:
        people = func.count().filter(_positive_char_tag())
        row = (await self.session.execute(
            self._tagged(tag_id).add_columns(func.count().label("total"), people.label("people"))
        )).one()
        return {
            "total": row.total,
            "by_people": row.people,
            "by_matcher": row.total - row.people,
        }

    async def _artists(self, tag_id: int) -> dict:
        rows = (await self.session.execute(
            self._tagged(tag_id)
            .add_columns(ImageRecord.artist_id, func.count().label("n"))
            .group_by(ImageRecord.artist_id)
            .order_by(func.count().desc(), ImageRecord.artist_id)
        )).all()
        named = [r for r in rows if r.artist_id is not None]
        shown = named[:ARTIST_LIMIT]
        names = {}
        if shown:
            names = {
                a.id: a for a in await self.session.execute(
                    select(Artist.id, Artist.name, Artist.slug)
                    .where(Artist.id.in_([r.artist_id for r in shown]))
                )
            }
        return {
            "artists": [
                {
                    "id": r.artist_id, "name": names[r.artist_id].name,
                    "slug": names[r.artist_id].slug, "count": r.n,
                }
                for r in shown if r.artist_id in names
            ],
            "more_artists": len(named) - len(shown),
            "unattributed": sum(r.n for r in rows if r.artist_id is None),
        }

    async def _references(self, tag_id: int) -> list[dict]:
        still_tagged = exists().where(
            image_tag.c.image_record_id == ImageRegion.image_record_id,
            image_tag.c.tag_id == tag_id,
            _positive_char_tag(),
        )
        rows = (await self.session.execute(
            select(
                CharacterPrototype.id,
                CharacterPrototype.kind,
                ImageRegion.rx, ImageRegion.ry, ImageRegion.rw, ImageRegion.rh,
                ImageRecord.id.label("image_id"),
                ImageRecord.thumbnail_path, ImageRecord.sha256, ImageRecord.mime,
                ImageRecord.width, ImageRecord.height,
            )
            .join(ImageRegion, ImageRegion.id == CharacterPrototype.region_id)
            .join(ImageRecord, ImageRecord.id == ImageRegion.image_record_id)
            .where(CharacterPrototype.tag_id == tag_id, visibility.seen(self.viewer), still_tagged)
            .order_by(CharacterPrototype.kind, CharacterPrototype.id)
        )).all()
        return [
            {
                "id": r.id,
                # 'figure' (a whole figure or face) or 'head'.
                "kind": r.kind,
                "image_id": r.image_id,
                "thumbnail_url": thumbnail_url(r.thumbnail_path, r.sha256, r.mime),
                "width": r.width,
                "height": r.height,
                "crop": (
                    {"x": r.rx, "y": r.ry, "w": r.rw, "h": r.rh}
                    if r.rw > 0 and r.rh > 0 else None
                ),
            }
            for r in rows
        ]

    async def read(self, tag_id: int) -> dict:
        tag = await self._character(tag_id)
        fandom = None
        if tag.fandom_id is not None:
            f = await self.session.get(Tag, tag.fandom_id)
            if f is not None:
                fandom = {"id": f.id, "name": f.name}
        return {
            "id": tag.id,
            "name": tag.name,
            "fandom": fandom,
            "counts": await self._counts(tag_id),
            **await self._artists(tag_id),
            "references": await self._references(tag_id),
        }

    async def not_this_character(self, tag_id: int, image_id: int) -> bool:
        """Take the character off `image_id` and record the rejection. False
        when the picture doesn't carry it (or the account can't see it)."""
        await self._character(tag_id)
        carries = (await self.session.execute(
            select(exists().where(
                and_(image_tag.c.tag_id == tag_id, image_tag.c.image_record_id == image_id),
            )).where(
                exists().where(ImageRecord.id == image_id, visibility.seen(self.viewer))
            )
        )).scalar()
        if not carries:
            return False
        await BulkTagService(self.session).bulk_remove([image_id], tag_id)
        return True
