"""Sidecar tags as suggestions.

Tags that arrived beside a picture are offered in its Suggestions rail, for
each source switched on in the ML settings:

- `post`: the platform post's own tags, read from the post record every
  download and import keeps on the picture's provenance rows.
- `hydrus`: the tags a Hydrus export wrote beside the file (models.sidecar_tag).

A tag is never applied on its own. A namespace prefix gives its kind
(utils.sidecar_tags.split_namespace). A tag whose name, or an alias of that
name, is an existing tag of that kind is offered as that tag; a tag with no
prefix matches a general, character or fandom tag, in that order. A tag that
matches nothing is offered as a new tag, which accepting creates; until then
it is not a tag anywhere, so it never trains a head or reaches another picture.
"""

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    ImageProvenance,
    MLSettings,
    Tag,
    TagAlias,
    sidecar_tag,
    sidecar_tag_rejection,
)
from ...models.sidecar_tag import MAX_SIDECAR_KEY
from ...models.tag import TagKind
from ...utils.sidecar_tags import post_tags, split_namespace
from ..tag_service import normalize_tag_name

# The kinds a sidecar tag may match or become, in the order an unprefixed tag
# tries them.
SUGGESTIBLE_KINDS = ("general", "character", "fandom")


@dataclass(frozen=True)
class SidecarSuggestion:
    # `kind:name` lowercased. Identifies a new tag's dismissal on this picture.
    key: str
    display_name: str
    kind: str
    # The existing tag it names; None when accepting creates the tag.
    canonical_tag_id: int | None
    # Where it was found: 'post', 'hydrus', or both.
    sources: tuple[str, ...]
    rejected: bool = False


def sidecar_key(kind: str, name: str) -> str:
    return f"{kind}:{name.lower()}"[:MAX_SIDECAR_KEY]


async def _names_by_source(
    session: AsyncSession, image_id: int, settings: MLSettings,
) -> dict[str, list[str]]:
    """The raw sidecar tag names for this picture, per switched-on source."""
    out: dict[str, list[str]] = {}
    if settings.sidecar_post_tags_enabled:
        records = (await session.execute(
            select(ImageProvenance.captured_metadata)
            .where(ImageProvenance.image_record_id == image_id)
        )).scalars().all()
        names = [n for record in records for n in post_tags(record)]
        if names:
            out["post"] = names
    if settings.sidecar_hydrus_tags_enabled:
        names = (await session.execute(
            select(sidecar_tag.c.name).where(
                sidecar_tag.c.image_record_id == image_id,
                sidecar_tag.c.source == "hydrus",
            )
        )).scalars().all()
        if names:
            out["hydrus"] = list(names)
    return out


async def _existing_tags(
    session: AsyncSession, lowered: set[str],
) -> dict[str, dict[str, tuple[int, str]]]:
    """For each lowercased name, the existing tag of each suggestible kind it
    names: {name: {kind: (tag id, tag name)}}. A tag's own name wins over an
    alias of another tag."""
    kinds = [TagKind(k) for k in SUGGESTIBLE_KINDS]
    names = sorted(lowered)
    found: dict[str, dict[str, tuple[int, str]]] = {}
    rows = (await session.execute(
        select(Tag.id, Tag.name, Tag.kind)
        .where(func.lower(Tag.name).in_(names), Tag.kind.in_(kinds))
        .order_by(Tag.id)
    )).all()
    for tag_id, name, kind in rows:
        found.setdefault(name.lower(), {}).setdefault(kind.value, (tag_id, name))
    aliases = (await session.execute(
        select(TagAlias.alias_string, TagAlias.alias_category, Tag.id, Tag.name)
        .join(Tag, Tag.id == TagAlias.canonical_tag_id)
        .where(
            func.lower(TagAlias.alias_string).in_(names),
            TagAlias.alias_category.in_(SUGGESTIBLE_KINDS),
        )
        .order_by(Tag.id)
    )).all()
    for alias, category, tag_id, name in aliases:
        found.setdefault(alias.lower(), {}).setdefault(category, (tag_id, name))
    return found


async def sidecar_suggestions(
    session: AsyncSession, image_id: int, *,
    applied: set[int], rejected_tags: set[int],
) -> list[SidecarSuggestion]:
    """This picture's sidecar tags as suggestions: existing tags first, then
    new ones, by name; dismissed ones last. Tags already on the picture are
    left out."""
    settings = await MLSettings.load(session)
    by_source = await _names_by_source(session, image_id, settings)
    if not by_source:
        return []

    wanted: dict[tuple[str | None, str], dict] = {}
    for source, raws in by_source.items():
        for raw in raws:
            split = split_namespace(raw)
            if split is None:
                continue
            kind, name = split
            entry = wanted.setdefault((kind, name.lower()), {"name": name, "sources": set()})
            entry["sources"].add(source)
    if not wanted:
        return []

    existing = await _existing_tags(session, {lname for _, lname in wanted})
    dismissed = set((await session.execute(
        select(sidecar_tag_rejection.c.key)
        .where(sidecar_tag_rejection.c.image_record_id == image_id)
    )).scalars().all())

    out: dict[str, SidecarSuggestion] = {}
    for (kind, lname), entry in wanted.items():
        found = existing.get(lname, {})
        tried = (kind,) if kind else SUGGESTIBLE_KINDS
        match = next(((k, found[k]) for k in tried if k in found), None)
        if match is not None:
            tag_kind, (tag_id, display) = match
            if tag_id in applied:
                continue
            rejected = tag_id in rejected_tags
        else:
            tag_kind, tag_id = kind or "general", None
            display = normalize_tag_name(entry["name"])
        key = sidecar_key(tag_kind, display)
        if tag_id is None:
            rejected = key in dismissed
        # Two spellings can land on one tag (a post's "Alice" and Hydrus's
        # "character:alice"); they are one suggestion found in both places.
        prev = out.get(key)
        sources = entry["sources"] | set(prev.sources if prev else ())
        out[key] = SidecarSuggestion(
            key=key, display_name=display, kind=tag_kind, canonical_tag_id=tag_id,
            sources=tuple(sorted(sources)), rejected=rejected,
        )
    return sorted(
        out.values(),
        key=lambda s: (s.rejected, s.canonical_tag_id is None, s.display_name.lower()),
    )


async def dismiss_new(session: AsyncSession, image_id: int, key: str) -> None:
    """Dismiss a new-tag sidecar suggestion on one picture."""
    await session.execute(
        insert(sidecar_tag_rejection)
        .values(image_record_id=image_id, key=key[:MAX_SIDECAR_KEY])
        .on_conflict_do_nothing()
    )


async def undismiss_new(session: AsyncSession, image_id: int, key: str) -> None:
    await session.execute(
        delete(sidecar_tag_rejection).where(
            sidecar_tag_rejection.c.image_record_id == image_id,
            sidecar_tag_rejection.c.key == key[:MAX_SIDECAR_KEY],
        )
    )
