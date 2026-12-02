"""Head crops in the character matcher: a picture's heads are compared with a
character's head references and its figures with its figure references, and
the better score counts — in suggestions, the auto-apply sweep, retraction and
the prototype builder."""
import pytest
from sqlalchemy import func, select

from backend.app.models import (
    CcipPrototypeState,
    CharacterPrototype,
    ImageRegion,
    MLSettings,
    Tag,
    TagKind,
)
from backend.app.models.tag import image_tag
from backend.app.services.ml.ccip import match_image
from backend.app.services.ml.character_prototypes import (
    refresh_character_prototypes,
    retract_auto_applied_ccip,
)
from tests.factories import make_image as _img_sync
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration


def _ccip(slot: int) -> list[float]:
    v = [0.0] * 768
    v[slot] = 1.0
    return v


def _region(kind: str, image_id: int, ccip, bbox=(0.0, 0.0, 1.0, 1.0)) -> ImageRegion:
    return ImageRegion(
        image_record_id=image_id, kind=kind,
        rx=bbox[0], ry=bbox[1], rw=bbox[2], rh=bbox[3],
        ccip_embedding=ccip, embedding_version="ccip-test",
        detector_version="booru:head" if kind == "head" else "person-m",
    )


def _tag_row(image_id: int, tag_id: int, source: str = "manual"):
    return image_tag.insert().values(
        image_record_id=image_id, tag_id=tag_id, source=source,
    )


async def _char(db, name: str) -> Tag:
    t = Tag(name=name, kind=TagKind.character)
    db.add(t)
    await db.flush()
    return t


@pytest.mark.asyncio
async def test_a_character_is_found_by_its_head_and_the_match_points_at_the_head(db):
    raven = await _char(db, "Raven")
    ref = await _img(db, "j1" * 32)
    db.add(_region("figure", ref.id, _ccip(0)))
    db.add(_region("head", ref.id, _ccip(1)))
    await db.execute(_tag_row(ref.id, raven.id))
    query = await _img(db, "j2" * 32)
    db.add(_region("figure", query.id, _ccip(9)))                    # figure differs
    db.add(_region("head", query.id, _ccip(1), (0.4, 0.1, 0.2, 0.2)))  # head matches
    await db.commit()

    m = next(x for x in await match_image(db, query.id) if x["tag_id"] == raven.id)
    assert m["score"] > 0.99
    assert m["grounding"]["kind"] == "head"
    assert m["grounding"]["bbox"] == pytest.approx([0.4, 0.1, 0.2, 0.2])


@pytest.mark.asyncio
async def test_a_head_is_never_compared_with_a_figure_prototype(db):
    raven = await _char(db, "Raven")
    db.add(CharacterPrototype(tag_id=raven.id, kind="figure", ccip_embedding=_ccip(0)))
    db.add(CcipPrototypeState(tag_id=raven.id, fingerprint="1:1"))
    query = await _img(db, "j3" * 32)
    db.add(_region("head", query.id, _ccip(0)))      # same vector, but a head
    await db.commit()

    assert all(m["tag_id"] != raven.id for m in await match_image(db, query.id))


@pytest.mark.asyncio
async def test_the_sweep_auto_tags_a_picture_whose_head_matches(db):
    raven = await _char(db, "Raven")
    ref = await _img(db, "j4" * 32)
    db.add(_region("figure", ref.id, _ccip(0)))
    db.add(_region("head", ref.id, _ccip(1)))
    await db.execute(_tag_row(ref.id, raven.id))
    query = await _img(db, "j5" * 32)
    db.add(_region("figure", query.id, _ccip(9)))
    db.add(_region("head", query.id, _ccip(1)))
    other = await _img(db, "j6" * 32)
    db.add(_region("figure", other.id, _ccip(9)))
    db.add(_region("head", other.id, _ccip(8)))
    await db.commit()

    from backend.app.tasks.ml import scheduled_ccip_auto_apply
    assert scheduled_ccip_auto_apply() == "applied=1"

    rows = (await db.execute(
        select(image_tag.c.image_record_id, image_tag.c.source)
        .where(image_tag.c.tag_id == raven.id)
    )).all()
    assert (query.id, "ccip_auto") in rows
    assert all(iid != other.id for iid, _ in rows)


def test_retraction_keeps_an_auto_tag_its_head_still_supports(db_sync):
    raven = Tag(name="Raven", kind=TagKind.character)
    db_sync.add(raven)
    db_sync.flush()
    db_sync.add(CharacterPrototype(tag_id=raven.id, kind="figure", ccip_embedding=_ccip(0)))
    db_sync.add(CharacterPrototype(tag_id=raven.id, kind="head", ccip_embedding=_ccip(1)))
    kept = _img_sync(db_sync, "j7" * 32)
    gone = _img_sync(db_sync, "j8" * 32)
    for img, head in ((kept, 1), (gone, 6)):
        db_sync.add(_region("figure", img.id, _ccip(5)))
        db_sync.add(_region("head", img.id, _ccip(head)))
        db_sync.execute(_tag_row(img.id, raven.id, "ccip_auto"))
    db_sync.commit()

    assert retract_auto_applied_ccip(db_sync) == 1
    left = db_sync.execute(
        select(image_tag.c.image_record_id).where(image_tag.c.tag_id == raven.id)
    ).scalars().all()
    assert left == [kept.id]


def test_prototypes_keep_heads_and_figures_apart_and_cap_each(db_sync):
    s = db_sync.execute(select(MLSettings).where(MLSettings.id == 1)).scalar_one()
    s.ccip_prototype_cap = 2
    raven = Tag(name="Raven", kind=TagKind.character)
    db_sync.add(raven)
    db_sync.flush()
    for i in range(3):
        img = _img_sync(db_sync, f"k{i}" * 32)
        db_sync.add(_region("figure", img.id, _ccip(i)))
        db_sync.add(_region("head", img.id, _ccip(10 + i)))
        db_sync.execute(_tag_row(img.id, raven.id))
    db_sync.commit()

    refresh_character_prototypes(db_sync)
    by_kind = dict(db_sync.execute(
        select(CharacterPrototype.kind, func.count())
        .where(CharacterPrototype.tag_id == raven.id)
        .group_by(CharacterPrototype.kind)
    ).all())
    assert by_kind == {"figure": 2, "head": 2}
