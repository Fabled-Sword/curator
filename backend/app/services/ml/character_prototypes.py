"""Precomputed CCIP character prototypes — incremental builder.

Turns the per-character CCIP reference set into a precomputed artifact so the
matcher never rebuilds it on the request path. Sync (runs in the celery ml
worker via tasks.ml.refresh_character_prototypes); the async matcher only READS
the character_prototype table.

`refresh_character_prototypes`:
  1. Cheap GLOBAL gate — a few COUNTs (`_global_signature`). Unchanged + not
     `full` → no-op (nothing that affects references changed since last refresh).
  2. Per-character fingerprint diff (one GROUP BY) → rebuild ONLY the characters
     whose references changed (or are new); drop characters that lost all refs.
Each rebuild loads just ONE character's reference vectors, caps them to
MLSettings.ccip_prototype_cap, and replaces that character's prototype rows — so
cost scales with WHAT changed, not with the library size.

The reference PREDICATE (single-character, non-hygiene, figure and head CCIP)
is imported from ccip so the prototypes match exactly what the legacy matcher
selected. Each prototype records its group, 'figure' or 'head'.
"""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ...models import (
    CcipPrototypeState,
    CharacterPrototype,
    ImageRegion,
    MLSettings,
    Tag,
    TagKind,
    TagPositiveConfirmation,
)
from ...models.tag import image_tag
from .ccip import (
    IDENTITY_KINDS,
    _hygiene_tagged_images,
    _positive_char_tag,
    _single_character_images,
    best_match,
    kind_group,
    stack_groups,
)

# Salt for the per-character reference draw (`stable_sample`).
_SAMPLE_SEED = 1317
# Images whose figure vectors retraction reads in one query.
_RETRACT_CHUNK = 500


def _global_signature(session: Session) -> str:
    """Cheap 'could any references have changed' gate: character-tag count,
    figure-CCIP region count + max id, hygiene-tag count. A few COUNTs — the same
    quantities the legacy per-request signature used, now computed once per
    refresh instead of on every /suggestions call."""
    n_tags = session.execute(
        select(func.count())
        .select_from(image_tag)
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.kind == TagKind.character)
    ).scalar_one()
    n_regs, max_id = session.execute(
        select(func.count(), func.max(ImageRegion.id)).where(
            ImageRegion.kind.in_(IDENTITY_KINDS),
            ImageRegion.ccip_embedding.is_not(None),
        )
    ).one()
    n_hygiene = session.execute(
        select(func.count())
        .select_from(image_tag)
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.is_system.is_(True))
    ).scalar_one()
    # Character confirmations affect the reference set now that auto-tags only
    # seed references once confirmed — so a confirm must trip the
    # gate, or the per-character diff (which reflects it) never runs.
    n_conf = session.execute(
        select(func.count())
        .select_from(TagPositiveConfirmation)
        .join(Tag, Tag.id == TagPositiveConfirmation.tag_id)
        .where(Tag.kind == TagKind.character)
    ).scalar_one()
    return f"{n_tags}:{n_regs}:{max_id or 0}:{n_hygiene}:{n_conf}"


def _current_fingerprints(session: Session) -> dict[int, str]:
    """Per-character (reference count, max reference region id) over the SAME
    predicate the matcher's references use. One GROUP BY → the change detector:
    a character whose fingerprint moved (gained/lost a reference) needs a
    rebuild; everyone else is left untouched."""
    rows = session.execute(
        select(
            image_tag.c.tag_id,
            func.count(ImageRegion.id),
            func.max(ImageRegion.id),
        )
        .select_from(ImageRegion)
        .join(
            image_tag,
            image_tag.c.image_record_id == ImageRegion.image_record_id,
        )
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.kind == TagKind.character)
        .where(_positive_char_tag())
        .where(ImageRegion.kind.in_(IDENTITY_KINDS))
        .where(ImageRegion.ccip_embedding.is_not(None))
        .where(ImageRegion.image_record_id.in_(_single_character_images()))
        .where(ImageRegion.image_record_id.not_in(_hygiene_tagged_images()))
        .group_by(image_tag.c.tag_id)
    ).all()
    return {tag_id: f"{cnt}:{mx}" for tag_id, cnt, mx in rows}


def stable_sample[T](
    items: Sequence[tuple[int, T]], cap: int, salt: str
) -> list[tuple[int, T]]:
    """Keep `cap` of `items` (pairs whose first element is a region id), chosen
    by a hash of `salt` and the region id: each item gets a fixed rank and the
    `cap` lowest ranks are kept.

    The result depends only on WHICH ids are present, never on their order, so
    the database may return rows in any order and the draw is the same. Adding
    one item changes at most one member of the result, and removing one changes
    at most one, so a character's references move by one when one picture is
    tagged or untagged instead of being redrawn wholesale. A wholesale redraw
    shifts every borderline match, and the next retraction pass then removes
    auto tags the previous auto-apply added."""
    if cap <= 0 or len(items) <= cap:
        return list(items)

    def rank(item: tuple[int, T]) -> bytes:
        return hashlib.blake2b(f"{salt}:{item[0]}".encode(), digest_size=8).digest()

    return sorted(items, key=rank)[:cap]


def _rebuild_one(session: Session, tag_id: int, cap: int) -> int:
    """Replace ONE character's prototype rows from its current references, capped
    to `cap` per group (figure, head) so the heads never crowd out the figures.
    Loads only this character's vectors (bounded by its popularity)."""
    rows = session.execute(
        select(ImageRegion.id, ImageRegion.kind, ImageRegion.ccip_embedding)
        .select_from(ImageRegion)
        .join(
            image_tag,
            image_tag.c.image_record_id == ImageRegion.image_record_id,
        )
        .where(image_tag.c.tag_id == tag_id)
        .where(_positive_char_tag())
        .where(ImageRegion.kind.in_(IDENTITY_KINDS))
        .where(ImageRegion.ccip_embedding.is_not(None))
        .where(ImageRegion.image_record_id.in_(_single_character_images()))
        .where(ImageRegion.image_record_id.not_in(_hygiene_tagged_images()))
    ).all()
    by_group: dict[str, list] = {}
    for region_id, kind, vec in rows:
        by_group.setdefault(kind_group(kind), []).append((region_id, vec))
    # Cap for bounded MATCH cost. A hash-ranked draw (not most-recent) keeps the
    # prototypes spread across the whole reference set, and stays put as the set
    # grows or the rows come back in another order.
    for group, picked in by_group.items():
        by_group[group] = stable_sample(picked, cap, f"{_SAMPLE_SEED}:{tag_id}:{group}")
    session.execute(
        delete(CharacterPrototype).where(CharacterPrototype.tag_id == tag_id)
    )
    n = 0
    for group, picked in by_group.items():
        for region_id, vec in picked:
            session.add(
                CharacterPrototype(
                    tag_id=tag_id, kind=group, region_id=region_id,
                    ccip_embedding=vec,
                )
            )
            n += 1
    return n


def refresh_character_prototypes(
    session: Session, *, full: bool = False
) -> dict[str, int | bool]:
    """Incrementally refresh the prototype store. `full=True` rebuilds every
    character regardless of the gate/fingerprints (nightly reconcile). Returns
    {skipped, rebuilt, removed}; commits."""
    settings = MLSettings.load_sync(session)
    sig = _global_signature(session)
    if not full and settings.ccip_ref_signature == sig:
        return {"skipped": True, "rebuilt": 0, "removed": 0}

    cap = settings.ccip_prototype_cap
    current = _current_fingerprints(session)
    stored = dict(
        session.execute(
            select(CcipPrototypeState.tag_id, CcipPrototypeState.fingerprint)
        ).all()
    )
    now = datetime.now(UTC)
    rebuilt = 0
    for tag_id, fp in current.items():
        if full or stored.get(tag_id) != fp:
            _rebuild_one(session, tag_id, cap)
            state = session.get(CcipPrototypeState, tag_id)
            if state is None:
                state = CcipPrototypeState(tag_id=tag_id)
                session.add(state)
            state.fingerprint = fp
            state.updated_at = now
            rebuilt += 1
    # Characters that lost every reference (refs removed / re-kinded / image now
    # multi-character) → drop their prototypes + state so they stop matching.
    removed = 0
    for tag_id in set(stored) - set(current):
        session.execute(
            delete(CharacterPrototype).where(CharacterPrototype.tag_id == tag_id)
        )
        session.execute(
            delete(CcipPrototypeState).where(CcipPrototypeState.tag_id == tag_id)
        )
        removed += 1

    settings.ccip_ref_signature = sig
    session.commit()
    return {"skipped": False, "rebuilt": rebuilt, "removed": removed}


def prototype_references(session: Session) -> dict[int, dict]:
    """Each character's stored prototype vectors as {tag_id: {group:
    L2-normalised matrix}}, the groups being 'figure' and 'head'.

    The one reference set CCIP auto-apply, its retraction and the suggestion
    matcher all judge by. Its references are human-applied or confirmed tags on
    single-character images that carry no system tag, so an auto-applied tag
    never becomes evidence for the next one, and a tag the sweep applies is one
    the retraction would keep."""
    import numpy as np

    pairs: dict[int, list] = {}
    for tag_id, kind, vec in session.execute(
        select(
            CharacterPrototype.tag_id, CharacterPrototype.kind,
            CharacterPrototype.ccip_embedding,
        ).order_by(CharacterPrototype.tag_id, CharacterPrototype.id)
    ):
        pairs.setdefault(tag_id, []).append((kind, vec))
    return {tag_id: stack_groups(p, np) for tag_id, p in pairs.items()}


def retract_auto_applied_ccip(session: Session) -> int:
    """Soft auto-apply for CCIP character tags: re-score every
    standing source='ccip_auto' character tag against that character's prototypes
    and REMOVE the ones whose best figure or head match is now BELOW
    ccip_auto_apply_threshold. Skips operator-confirmed tags. SILENT — a low score
    isn't proof the tag was wrong (that's reserved for an operator removal). No-op
    unless ccip_auto_apply_enabled. An image with no figure or head vectors is
    left alone (can't judge → keep), and so is one that shares no group with the
    character's prototypes.

    A character with no prototypes has nothing an auto tag could have matched:
    auto-apply only tags characters with references, so its ccip_auto tags are
    left over from a reference set that has since lost them, and they go. When
    the prototype store is empty altogether (a fresh install, or a model change
    before the refresh has rebuilt it) nothing is judged at all. Returns
    n_retracted."""
    import numpy as np

    settings = MLSettings.load_sync(session)
    if not settings.ccip_auto_apply_enabled:
        return 0
    thr = float(settings.ccip_auto_apply_threshold)
    pairs = session.execute(
        select(image_tag.c.image_record_id, image_tag.c.tag_id)
        .where(image_tag.c.source == "ccip_auto")
    ).all()
    if not pairs:
        return 0
    confirmed = {
        (iid, tid) for iid, tid in session.execute(
            select(
                TagPositiveConfirmation.image_record_id,
                TagPositiveConfirmation.tag_id,
            )
        ).all()
    }
    refs = prototype_references(session)
    if not refs:
        return 0
    unconfirmed = [(iid, tid) for iid, tid in pairs if (iid, tid) not in confirmed]
    retracted = 0
    orphaned = {tid for _iid, tid in unconfirmed if tid not in refs}
    for tid in orphaned:
        retracted += session.execute(
            image_tag.delete()
            .where(image_tag.c.tag_id == tid)
            .where(image_tag.c.source == "ccip_auto")
            .where(image_tag.c.image_record_id.not_in(
                select(TagPositiveConfirmation.image_record_id)
                .where(TagPositiveConfirmation.tag_id == tid)
            ))
        ).rowcount or 0
    by_image: dict[int, list[int]] = {}
    for iid, tid in unconfirmed:
        if tid in refs:
            by_image.setdefault(iid, []).append(tid)
    image_ids = list(by_image)
    # The figure and head vectors are read a chunk of images per query rather
    # than one query per tag; an image tagged with two characters is read once.
    for start in range(0, len(image_ids), _RETRACT_CHUNK):
        chunk = image_ids[start:start + _RETRACT_CHUNK]
        regions: dict[int, list] = {}
        for iid, kind, vec in session.execute(
            select(
                ImageRegion.image_record_id, ImageRegion.kind,
                ImageRegion.ccip_embedding,
            )
            .where(ImageRegion.image_record_id.in_(chunk))
            .where(ImageRegion.kind.in_(IDENTITY_KINDS))
            .where(ImageRegion.ccip_embedding.is_not(None))
        ):
            regions.setdefault(iid, []).append((kind, vec))
        for iid in chunk:
            found = regions.get(iid)
            if not found:
                continue                       # no figure or head vectors → keep
            Q = stack_groups(found, np)
            for tid in by_image[iid]:
                hit = best_match(Q, refs[tid], np)
                if hit is not None and hit[0] < thr:
                    session.execute(
                        image_tag.delete()
                        .where(image_tag.c.image_record_id == iid)
                        .where(image_tag.c.tag_id == tid)
                        .where(image_tag.c.source == "ccip_auto")
                    )
                    retracted += 1
    session.commit()
    return retracted
