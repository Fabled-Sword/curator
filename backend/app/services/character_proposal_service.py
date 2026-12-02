"""Reviewing the look-alike groups: name a group a batch at a time, or
dismiss it.

The nightly job (`services.ml.character_groups`) writes the groups. Here the
operator works through them:

- **A batch** is the next `BATCH` pictures of a group still to review, the
  most typical first. However large the group, nothing beyond the batch the
  operator saw is tagged.
- **Naming** tags the batch's pictures the operator kept with the character,
  as `ml_accepted`: a label from the operator, so they become the
  character's references. Pictures they unticked are taken out of the group
  for good. The group then stays open, named, so its next batch comes back
  as "More of X?". Once no picture is left to review it is closed as named.
- **Dismissing** closes the group, and a later group of mostly the same
  pictures is not offered again.

The rest of a large group is left to the character matcher once the named
pictures are references: it suggests the character on close matches and
applies it on its own only when very sure, and those tags never become
references.

The tagger's name guesses beside a group are mapped to the operator's tags
here: an exact name, an alias, or the same words in another order or
romanization ("Ochaco" and "Ochako") is offered as that tag; anything else
as a new character.
"""

from __future__ import annotations

import re

from sqlalchemy import and_, cast, delete, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    CharacterProposal,
    CharacterProposalExclusion,
    ImageRecord,
    ImageRegion,
    Tag,
    TagAlias,
    TagKind,
    TagSuggestionRejection,
    sidecar_tag_rejection,
)
from ..models.tag import image_tag
from .gallery_service import thumbnail_url
from .ml.character_groups import DISMISSED, NAMED, PENDING
from .ml.sidecar_suggestions import sidecar_key
from .ml.tag_name import normalize
from .ml.training_data import _AUTO_SOURCES
from .tag_query import fandom_join_alias
from .tag_service import TagService, normalize_tag_name

# Pictures shown, and at most tagged, per review of a group.
BATCH = 30
# How many of a group's name guesses the image viewer offers for one picture.
VIEWER_GUESSES = 3

_DISAMBIG = re.compile(r"_\(([^)]*)\)\s*$")


class CharacterProposalError(ValueError):
    """A request the review cannot carry out; the message says why."""


def fold(name: str) -> str:
    """A name reduced so that spellings of one name meet: case, word order,
    underscores, a trailing (series) qualifier and long vowels (ou, uu)
    folded away."""
    s = (normalize(name) or "").lower()
    s = s.replace("ou", "o").replace("uu", "u")
    return " ".join(sorted(s.split()))


def series_hint(raw: str) -> str | None:
    """The series in a tagger name's trailing qualifier: `power_(chainsaw_man)`
    gives "Chainsaw Man"."""
    m = _DISAMBIG.search(raw or "")
    return normalize(m.group(1)) if m else None


class CharacterProposalService:
    def __init__(self, session: AsyncSession):
        self.session = session

    # ---- reading ------------------------------------------------------------

    async def _char_tagged(self, image_ids: list[int]) -> set[int]:
        """Of `image_ids`, the pictures that carry any character tag now."""
        if not image_ids:
            return set()
        rows = await self.session.execute(
            select(image_tag.c.image_record_id)
            .join(Tag, Tag.id == image_tag.c.tag_id)
            .where(image_tag.c.image_record_id.in_(image_ids), Tag.kind == TagKind.character)
        )
        return set(rows.scalars())

    async def _excluded(self, proposal_ids: list[int]) -> dict[int, set[int]]:
        if not proposal_ids:
            return {}
        out: dict[int, set[int]] = {}
        for pid, iid in await self.session.execute(
            select(CharacterProposalExclusion.proposal_id,
                   CharacterProposalExclusion.image_record_id)
            .where(CharacterProposalExclusion.proposal_id.in_(proposal_ids))
        ):
            out.setdefault(pid, set()).add(iid)
        return out

    async def _to_review(self, props: list[CharacterProposal]) -> dict[int, list[tuple[int, int]]]:
        """Each proposal's (picture, figure region) pairs still to review, in
        the group's order: not taken out, and not given a character since the
        group was built."""
        tagged = await self._char_tagged([i for p in props for i in p.image_ids])
        excluded = await self._excluded([p.id for p in props])
        out = {}
        for p in props:
            drop = tagged | excluded.get(p.id, set())
            out[p.id] = [
                (i, r) for i, r in zip(p.image_ids, p.region_ids, strict=False) if i not in drop
            ]
        return out

    async def _tags(self, tag_ids: set[int]) -> dict[int, dict]:
        if not tag_ids:
            return {}
        fandom = fandom_join_alias()
        rows = await self.session.execute(
            select(Tag.id, Tag.name, fandom.c.name.label("fandom_name"))
            .select_from(Tag.__table__.outerjoin(fandom, Tag.fandom_id == fandom.c.id))
            .where(Tag.id.in_(tag_ids))
        )
        return {r.id: {"id": r.id, "name": r.name, "fandom_name": r.fandom_name} for r in rows}

    async def _character_index(self) -> dict[str, int]:
        """Folded name -> character tag id, from the character tags' names and
        their aliases. A folded name two tags share is left out: it decides
        nothing."""
        seen: dict[str, set[int]] = {}
        for tid, name in await self.session.execute(
            select(Tag.id, Tag.name).where(Tag.kind == TagKind.character)
        ):
            seen.setdefault(fold(name), set()).add(tid)
        for alias, tid in await self.session.execute(
            select(TagAlias.alias_string, TagAlias.canonical_tag_id)
            .join(Tag, Tag.id == TagAlias.canonical_tag_id)
            .where(Tag.kind == TagKind.character)
        ):
            seen.setdefault(fold(alias), set()).add(tid)
        return {k: next(iter(v)) for k, v in seen.items() if k and len(v) == 1}

    async def _batch(self, pairs: list[tuple[int, int]]) -> list[dict]:
        """The pictures of one batch with their thumbnail and, where the
        figure region still exists, the figure's box to crop to."""
        ids = [i for i, _ in pairs]
        pics = {
            r.id: r for r in await self.session.execute(
                select(ImageRecord.id, ImageRecord.thumbnail_path, ImageRecord.sha256,
                       ImageRecord.mime, ImageRecord.width, ImageRecord.height)
                .where(ImageRecord.id.in_(ids))
            )
        }
        boxes = {
            r.id: r for r in await self.session.execute(
                select(ImageRegion.id, ImageRegion.image_record_id, ImageRegion.rx,
                       ImageRegion.ry, ImageRegion.rw, ImageRegion.rh)
                .where(ImageRegion.id.in_([r for _, r in pairs]))
            )
        }
        out = []
        for iid, rid in pairs:
            pic = pics.get(iid)
            if pic is None:
                continue
            box = boxes.get(rid)
            crop = None
            if box is not None and box.image_record_id == iid and box.rw > 0 and box.rh > 0:
                crop = {"x": box.rx, "y": box.ry, "w": box.rw, "h": box.rh}
            out.append({
                "image_id": iid,
                "thumbnail_url": thumbnail_url(pic.thumbnail_path, pic.sha256, pic.mime),
                "width": pic.width,
                "height": pic.height,
                "crop": crop,
            })
        return out

    async def count_pending(self) -> int:
        return await self.session.scalar(
            select(func.count()).select_from(CharacterProposal)
            .where(CharacterProposal.status == PENDING)
        ) or 0

    async def list_pending(self, *, offset: int = 0, limit: int = 20) -> dict:
        """A page of the open groups, each with its next batch to review.
        Groups already named come first ("More of X?"), then the largest."""
        props = (
            await self.session.execute(
                select(CharacterProposal)
                .where(CharacterProposal.status == PENDING)
                .order_by(
                    CharacterProposal.tag_id.is_(None),
                    CharacterProposal.n_pictures.desc(),
                    CharacterProposal.n_artists.desc(),
                    CharacterProposal.id,
                )
                .offset(offset).limit(limit)
            )
        ).scalars().all()
        return {
            "proposals": await self._cards(props),
            "total": await self.count_pending(),
            "batch_size": BATCH,
        }

    async def get_pending(self, proposal_id: int) -> dict | None:
        """One open group with its next batch, or None once it is closed or
        has nothing left to review."""
        prop = await self.session.get(CharacterProposal, proposal_id)
        if prop is None or prop.status != PENDING:
            return None
        cards = await self._cards([prop])
        return cards[0] if cards else None

    async def _cards(self, props: list[CharacterProposal]) -> list[dict]:
        review = await self._to_review(props)
        tags = await self._tags(
            {t for p in props for t in (p.tag_id, p.near_tag_id) if t is not None}
        )
        index = await self._character_index() if any(p.name_votes for p in props) else {}
        vote_tags = await self._tags({
            index[k] for p in props for v in p.name_votes
            if (k := fold(v.get("name", ""))) in index
        })
        rows = []
        for p in props:
            left = review[p.id]
            if not left:
                continue
            votes = []
            for v in p.name_votes or []:
                raw = v.get("name", "")
                tid = index.get(fold(raw))
                votes.append({
                    "name": normalize(raw) or raw,
                    "pictures": v.get("pictures", 0),
                    "tag": vote_tags.get(tid) if tid else None,
                    "series_hint": series_hint(raw),
                })
            rows.append({
                "id": p.id,
                "remaining": len(left),
                "n_artists": p.n_artists,
                "cohesion": p.cohesion,
                "named": tags.get(p.tag_id) if p.tag_id else None,
                "near": (
                    {**tags[p.near_tag_id], "score": p.near_score}
                    if p.near_tag_id in tags else None
                ),
                "name_votes": votes,
                "batch": await self._batch(left[:BATCH]),
            })
        return rows

    async def guesses_for_image(self, image_id: int) -> list[dict]:
        """The name guesses of the pending groups this picture is in, for its
        Suggestions in the image viewer: each group's first `VIEWER_GUESSES`
        guesses, offered as the operator's character tag where one matches and
        as a new character otherwise. A group the operator has already named
        offers that name instead. Accepting one tags only this picture
        (the usual accept route); the rest of the group stays for review here.

        Left out: groups the picture was taken out of, and guesses already on
        the picture. Dismissed guesses come back flagged, as other suggestions
        do. Shaped like a sidecar suggestion, so accepting, dismissing and
        undoing use the same routes and keys."""
        props = (await self.session.execute(
            select(CharacterProposal).where(
                CharacterProposal.status == PENDING,
                cast(CharacterProposal.image_ids, JSONB).contains([image_id]),
            ).order_by(CharacterProposal.id)
        )).scalars().all()
        props = [p for p in props if p.name_votes or p.tag_id is not None]
        if not props:
            return []
        excluded = set((await self.session.execute(
            select(CharacterProposalExclusion.proposal_id).where(
                CharacterProposalExclusion.image_record_id == image_id,
                CharacterProposalExclusion.proposal_id.in_([p.id for p in props]),
            )
        )).scalars())
        props = [p for p in props if p.id not in excluded]
        if not props:
            return []
        applied = set((await self.session.execute(
            select(image_tag.c.tag_id).where(image_tag.c.image_record_id == image_id)
        )).scalars())
        rejected_tags = set((await self.session.execute(
            select(TagSuggestionRejection.tag_id)
            .where(TagSuggestionRejection.image_record_id == image_id)
        )).scalars())
        dismissed = set((await self.session.execute(
            select(sidecar_tag_rejection.c.key)
            .where(sidecar_tag_rejection.c.image_record_id == image_id)
        )).scalars())
        index = await self._character_index()
        tags = await self._tags({
            index[k] for p in props for v in p.name_votes or []
            if (k := fold(v.get("name", ""))) in index
        } | {p.tag_id for p in props if p.tag_id is not None})

        out: dict[str, dict] = {}
        for p in props:
            # A group the operator has started naming offers that name: its
            # next batch is "More of X?" on the review screen too.
            guesses = (
                [{"tag_id": p.tag_id, "pictures": p.n_pictures}] if p.tag_id is not None
                else (p.name_votes or [])[:VIEWER_GUESSES]
            )
            for v in guesses:
                raw = v.get("name", "")
                tag = tags.get(v["tag_id"]) if "tag_id" in v else tags.get(index.get(fold(raw)))
                if tag is not None and tag["id"] in applied:
                    continue
                display = tag["name"] if tag else (normalize(raw) or raw)
                key = sidecar_key("character", display)
                if key in out:
                    continue
                out[key] = {
                    "key": key,
                    "display_name": display,
                    "category": "character",
                    "canonical_tag_id": tag["id"] if tag else None,
                    "sources": ["group"],
                    "rejected": (
                        tag["id"] in rejected_tags if tag else key in dismissed
                    ),
                    "group_id": p.id,
                    "group_size": p.n_pictures,
                    "pictures": v.get("pictures", 0),
                }
        return sorted(out.values(), key=lambda g: (g["rejected"], -g["pictures"]))

    # ---- deciding -----------------------------------------------------------

    async def _open(self, proposal_id: int) -> CharacterProposal:
        prop = await self.session.get(CharacterProposal, proposal_id)
        if prop is None:
            raise CharacterProposalError(f"group {proposal_id} not found")
        if prop.status != PENDING:
            raise CharacterProposalError(f"group {proposal_id} is already {prop.status}")
        return prop

    async def _character(self, tag_id: int | None, name: str | None,
                         fandom_id: int | None) -> Tag:
        if tag_id is not None:
            tag = await self.session.get(Tag, tag_id)
            if tag is None or tag.kind != TagKind.character:
                raise CharacterProposalError(f"tag {tag_id} is not a character")
            return tag
        name = normalize_tag_name((name or "").strip())[:200]
        if not name:
            raise CharacterProposalError("give the character a name or pick one")
        return await TagService(self.session).find_or_create(
            name, TagKind.character, fandom_id=fandom_id,
        )

    async def name(self, proposal_id: int, *, image_ids: list[int], left_out: list[int],
                   tag_id: int | None = None, name: str | None = None,
                   fandom_id: int | None = None) -> dict:
        """Tag the batch's kept pictures (`image_ids`) with the character and
        take `left_out` out of the group. Only pictures of the group are
        touched, and at most one batch of them is tagged."""
        prop = await self._open(proposal_id)
        members = set(prop.image_ids)
        keep = [i for i in dict.fromkeys(image_ids) if i in members]
        out_ids = [i for i in dict.fromkeys(left_out) if i in members and i not in keep]
        if not keep:
            raise CharacterProposalError("keep at least one picture to name")
        if len(keep) > BATCH:
            raise CharacterProposalError(f"name at most {BATCH} pictures at a time")
        tag = await self._character(tag_id, name, fandom_id)

        # A tag the matcher put there on its own becomes the operator's.
        stmt = pg_insert(image_tag).values([
            {"image_record_id": i, "tag_id": tag.id, "source": "ml_accepted"} for i in keep
        ])
        await self.session.execute(stmt.on_conflict_do_update(
            index_elements=["image_record_id", "tag_id"],
            set_={"source": "ml_accepted"},
            where=image_tag.c.source.in_(_AUTO_SOURCES),
        ))
        await self.session.execute(
            delete(TagSuggestionRejection).where(and_(
                TagSuggestionRejection.tag_id == tag.id,
                TagSuggestionRejection.image_record_id.in_(keep),
            ))
        )
        if out_ids:
            await self.session.execute(
                pg_insert(CharacterProposalExclusion)
                .values([{"proposal_id": prop.id, "image_record_id": i} for i in out_ids])
                .on_conflict_do_nothing()
            )

        done = set(keep) | set(out_ids)
        pairs = [
            (i, r) for i, r in zip(prop.image_ids, prop.region_ids, strict=False) if i not in done
        ]
        prop.image_ids = [i for i, _ in pairs]
        prop.region_ids = [r for _, r in pairs]
        prop.n_pictures = len(pairs)
        prop.tag_id = tag.id
        remaining = len((await self._to_review([prop]))[prop.id])
        if remaining == 0:
            prop.status = NAMED
        await self.session.flush()
        return {
            "tag": {"id": tag.id, "name": tag.name},
            "tagged": len(keep), "left_out": len(out_ids),
            "remaining": remaining, "status": prop.status,
        }

    async def dismiss(self, proposal_id: int) -> None:
        prop = await self._open(proposal_id)
        prop.status = DISMISSED
        await self.session.flush()
