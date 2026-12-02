"""Training hygiene: system-tagged images are ABSENT from other
concepts' training data and from CCIP reference prototypes.

sklearn only exists in the ml image, so these pin head_training_ids (the
sklearn-free selection split out of train_head) rather than a full fit —
the exclusion lives entirely in that selection.
"""
import pytest
from sqlalchemy import insert, select

from backend.app.models import (
    ImageRecord,
    ImageRegion,
    Tag,
    TagKind,
    TagSuggestionRejection,
)
from backend.app.models.tag import image_tag
from backend.app.services.ml import ccip
from backend.app.services.ml.heads import head_training_ids
from backend.app.services.ml.training_data import _hygiene_excluded_ids, _sample_unlabeled
from backend.app.services.tag_service import TagService

pytestmark = pytest.mark.integration

_CFG = {"min_positives": 2, "neg_ratio": 1}


async def _system_wip(db) -> Tag:
    return (await db.execute(
        select(Tag).where(Tag.is_system.is_(True), Tag.name == "wip")
    )).scalar_one()


async def _img(db, sha, *, embedded=True):
    rec = ImageRecord(
        path=f"/media/content/{sha}.jpg", sha256=sha, size_bytes=1, mime="image/jpeg",
        width=1, height=1, origin="imported_filesystem",
        integrity_status="unknown",
        siglip_embedding=([0.1] * 1152 if embedded else None),
    )
    db.add(rec)
    await db.flush()
    return rec


async def _apply(db, image_id, tag_id):
    await db.execute(insert(image_tag).values(
        image_record_id=image_id, tag_id=tag_id, source="manual",
    ))


@pytest.mark.asyncio
async def test_hygiene_excluded_ids(db):
    wip = await _system_wip(db)
    flagged = await _img(db, "a" * 64)
    await _img(db, "b" * 64)
    await _apply(db, flagged.id, wip.id)
    excluded = await db.run_sync(lambda s: _hygiene_excluded_ids(s))
    assert excluded == {flagged.id}


@pytest.mark.asyncio
async def test_head_selection_drops_hygiene_from_both_sides(db):
    """A wip-tagged image of concept X is neither a positive NOR a sampled
    negative for X — it is absent entirely."""
    wip = await _system_wip(db)
    concept = await TagService(db).find_or_create("concept_x", TagKind.general)
    clean_a = await _img(db, "a" * 64)
    clean_b = await _img(db, "b" * 64)
    flagged_pos = await _img(db, "c" * 64)     # X + wip: dropped positive
    negative_pool = await _img(db, "d" * 64)   # untagged: legit negative
    flagged_pool = await _img(db, "e" * 64)    # wip only: must not be sampled
    for img in (clean_a, clean_b, flagged_pos):
        await _apply(db, img.id, concept.id)
    await _apply(db, flagged_pos.id, wip.id)
    await _apply(db, flagged_pool.id, wip.id)

    ids = await db.run_sync(lambda s: head_training_ids(s, concept.id, _CFG))
    assert ids is not None
    pos_ids, neg_ids = ids
    assert set(pos_ids) == {clean_a.id, clean_b.id}
    assert negative_pool.id in neg_ids
    assert flagged_pos.id not in neg_ids
    assert flagged_pool.id not in neg_ids


@pytest.mark.asyncio
async def test_a_heads_own_auto_tags_leave_its_training_data_unchanged(db):
    """A head trains on what people labelled, so the tags it applied itself
    change nothing: an unconfirmed auto-tagged image is not a positive, and it
    stays in the negative draw like any unlabelled image. Pulled from the draw,
    each refit would lower the head's bar and it would creep onto its own
    output."""
    concept = await TagService(db).find_or_create("concept_x", TagKind.general)
    human_a = await _img(db, "a" * 64)
    human_b = await _img(db, "b" * 64)
    auto = await _img(db, "c" * 64)
    unlabelled = await _img(db, "d" * 64)
    for img in (human_a, human_b):
        await _apply(db, img.id, concept.id)
    before = await db.run_sync(lambda s: head_training_ids(s, concept.id, _CFG))

    await db.execute(insert(image_tag).values(
        image_record_id=auto.id, tag_id=concept.id, source="head_auto",
    ))
    after = await db.run_sync(lambda s: head_training_ids(s, concept.id, _CFG))

    assert [set(part) for part in after] == [set(part) for part in before]
    pos_ids, neg_ids = after
    assert set(pos_ids) == {human_a.id, human_b.id}
    assert {auto.id, unlabelled.id} <= set(neg_ids)


@pytest.mark.asyncio
async def test_a_rejected_or_human_tagged_image_is_not_drawn(db):
    """People's labels decide the pools: a rejection is a negative in its own
    right and a human tag is a positive, so neither is drawn again."""
    concept = await TagService(db).find_or_create("concept_x", TagKind.general)
    human_a = await _img(db, "a" * 64)
    human_b = await _img(db, "b" * 64)
    rejected = await _img(db, "c" * 64)
    for img in (human_a, human_b):
        await _apply(db, img.id, concept.id)
    db.add(TagSuggestionRejection(image_record_id=rejected.id, tag_id=concept.id))
    await db.flush()

    _, neg_ids = await db.run_sync(
        lambda s: head_training_ids(s, concept.id, _CFG)
    )
    assert neg_ids.count(rejected.id) == 1
    assert human_a.id not in neg_ids
    assert human_b.id not in neg_ids


@pytest.mark.asyncio
async def test_sampled_negatives_are_the_same_draw_for_the_same_head(db):
    """A head's sampled negatives are a fixed draw for its seed, so retraining
    on unchanged labels refits the same head. Another seed draws other images,
    and an excluded image is never drawn."""
    imgs = [await _img(db, f"{i:064x}") for i in range(30)]
    excluded = {imgs[0].id, imgs[1].id}

    def draw(seed):
        return lambda s: _sample_unlabeled(s, excluded, 8, seed=seed)

    first = await db.run_sync(draw(41))
    again = await db.run_sync(draw(41))
    other = await db.run_sync(draw(42))
    assert len(first) == 8
    assert first == again
    assert first != other
    assert not excluded & set(first + other)


@pytest.mark.asyncio
async def test_system_tags_own_head_keeps_hygiene_positives(db):
    """The wip head itself trains ON wip-tagged images — that's what makes
    auto-flagging work."""
    wip = await _system_wip(db)
    one = await _img(db, "a" * 64)
    two = await _img(db, "b" * 64)
    await _img(db, "c" * 64)  # negative pool
    await _apply(db, one.id, wip.id)
    await _apply(db, two.id, wip.id)

    ids = await db.run_sync(lambda s: head_training_ids(s, wip.id, _CFG))
    assert ids is not None
    pos_ids, _ = ids
    assert set(pos_ids) == {one.id, two.id}


@pytest.mark.asyncio
async def test_ccip_references_skip_hygiene_images(db):
    """A wip's figure region must never become an identity prototype, even on
    a single-character image."""
    ccip._REF_CACHE.update(sig=None, refs=None)
    wip = await _system_wip(db)
    char = await TagService(db).find_or_create("Char A", TagKind.character)

    clean = await _img(db, "a" * 64)
    flagged = await _img(db, "b" * 64)
    for img, slot in ((clean, 0), (flagged, 1)):
        vec = [0.0] * 768
        vec[slot] = 1.0
        db.add(ImageRegion(
            image_record_id=img.id, kind="figure",
            rx=0.0, ry=0.0, rw=1.0, rh=1.0,
            ccip_embedding=vec, embedding_version="ccip-test",
        ))
        await _apply(db, img.id, char.id)
    await _apply(db, flagged.id, wip.id)
    await db.commit()

    refs = await ccip.character_references(db)
    vectors = refs.get(char.id, {}).get("figure", [])
    assert len(vectors) == 1
    assert float(vectors[0][0]) == pytest.approx(1.0)
    assert float(vectors[0][1]) == pytest.approx(0.0)
