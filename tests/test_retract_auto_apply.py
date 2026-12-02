"""Soft auto-apply: the retraction sweeps drop standing
head_auto/ccip_auto tags now below their threshold, keep the ones still above,
and never touch manual or operator-confirmed tags. Sync + sklearn-free (they
score with STORED weights/vectors), so tested directly via db_sync."""
import math

import pytest
from sqlalchemy import select

from backend.app.models import (
    CharacterPrototype,
    ImageRecord,
    ImageRegion,
    MLSettings,
    Tag,
    TagHead,
    TagKind,
    TagPositiveConfirmation,
)
from backend.app.models.tag import image_tag
from backend.app.services.ml.character_prototypes import retract_auto_applied_ccip
from backend.app.services.ml.heads import RETRACT_MARGIN, retract_auto_applied_heads

pytestmark = pytest.mark.integration


def _emb(slot: int) -> list[float]:
    v = [0.0] * 1152
    v[slot] = 3.0
    return v


def _ccip(slot: int) -> list[float]:
    v = [0.0] * 768
    v[slot] = 1.0
    return v


def _img(db, sha: str, emb=None) -> ImageRecord:
    img = ImageRecord(
        path=f"/media/content/{sha}.jpg", sha256=sha, size_bytes=1, mime="image/jpeg",
        width=1, height=1, origin="imported_filesystem",
        integrity_status="unknown", siglip_embedding=emb,
    )
    db.add(img)
    db.flush()
    return img


def _figure(db, image_id: int, ccip) -> None:
    db.add(ImageRegion(
        image_record_id=image_id, kind="figure",
        rx=0.0, ry=0.0, rw=1.0, rh=1.0,
        ccip_embedding=ccip, embedding_version="ccip-test",
    ))
    db.flush()


def _tag(db, name: str, kind: TagKind) -> Tag:
    t = Tag(name=name, kind=kind)
    db.add(t)
    db.flush()
    return t


def _apply(db, image_id: int, tag_id: int, source: str) -> None:
    db.execute(image_tag.insert().values(
        image_record_id=image_id, tag_id=tag_id, source=source,
    ))


def _version(db) -> str:
    return db.execute(
        select(MLSettings.embedder_model_version).where(MLSettings.id == 1)
    ).scalar_one()


def _head(db, tag_id: int, slot: int, threshold: float, version: str) -> None:
    w = [0.0] * 1152
    w[slot] = 1.0
    db.add(TagHead(
        tag_id=tag_id, embedding_version=version, weights=w, bias=0.0,
        suggest_threshold=0.5, auto_apply_threshold=threshold,
        n_pos=60, n_neg=180, ap=0.9, precision_cv=0.98, recall=0.7,
    ))
    db.flush()


def _has_tag(db, image_id: int, tag_id: int) -> bool:
    return db.execute(
        select(image_tag.c.tag_id)
        .where(image_tag.c.image_record_id == image_id)
        .where(image_tag.c.tag_id == tag_id)
    ).first() is not None


def test_retract_head_auto(db_sync):
    ver = _version(db_sync)
    tag = _tag(db_sync, "glasses", TagKind.general)
    _head(db_sync, tag.id, slot=0, threshold=0.7, version=ver)
    hi = _img(db_sync, "a" * 64, _emb(0))     # aligned → ~0.73 ≥ 0.7 → keep
    lo = _img(db_sync, "b" * 64, _emb(5))     # orthogonal → 0.5 < 0.7 → retract
    man = _img(db_sync, "c" * 64, _emb(5))    # low score but manual → keep
    conf = _img(db_sync, "d" * 64, _emb(5))   # low score, head_auto, CONFIRMED → keep
    _apply(db_sync, hi.id, tag.id, "head_auto")
    _apply(db_sync, lo.id, tag.id, "head_auto")
    _apply(db_sync, man.id, tag.id, "manual")
    _apply(db_sync, conf.id, tag.id, "head_auto")
    db_sync.add(TagPositiveConfirmation(image_record_id=conf.id, tag_id=tag.id))
    db_sync.commit()

    assert retract_auto_applied_heads(db_sync) == 1
    assert not _has_tag(db_sync, lo.id, tag.id)     # retracted (below threshold)
    assert _has_tag(db_sync, hi.id, tag.id)         # kept (still above)
    assert _has_tag(db_sync, man.id, tag.id)        # kept (manual, not auto)
    assert _has_tag(db_sync, conf.id, tag.id)       # kept (operator-confirmed)


def test_retract_head_auto_keeps_a_tag_just_under_the_threshold(db_sync):
    """A retrain moves a head's threshold a little each time. A tag scoring
    within RETRACT_MARGIN below the threshold stays; one further below goes."""
    ver = _version(db_sync)
    tag = _tag(db_sync, "glasses", TagKind.general)
    _head(db_sync, tag.id, slot=0, threshold=0.7, version=ver)

    def scoring(z: float) -> list[float]:
        # A unit vector whose weight-0 component is z, so the score is sigmoid(z).
        v = [0.0] * 1152
        v[0], v[1] = z, math.sqrt(1 - z * z)
        return v

    near = _img(db_sync, "p" * 64, scoring(0.754))    # sigmoid ≈ 0.680: kept
    far = _img(db_sync, "q" * 64, scoring(0.5))       # sigmoid ≈ 0.622: retracted
    _apply(db_sync, near.id, tag.id, "head_auto")
    _apply(db_sync, far.id, tag.id, "head_auto")
    db_sync.commit()

    assert 0.7 - RETRACT_MARGIN < 0.680 < 0.7
    assert retract_auto_applied_heads(db_sync) == 1
    assert _has_tag(db_sync, near.id, tag.id)
    assert not _has_tag(db_sync, far.id, tag.id)


def test_retract_head_auto_noop_when_disabled(db_sync):
    s = db_sync.execute(select(MLSettings).where(MLSettings.id == 1)).scalar_one()
    s.head_auto_apply_enabled = False
    ver = _version(db_sync)
    tag = _tag(db_sync, "glasses", TagKind.general)
    _head(db_sync, tag.id, slot=0, threshold=0.7, version=ver)
    lo = _img(db_sync, "e" * 64, _emb(5))     # would be below threshold
    _apply(db_sync, lo.id, tag.id, "head_auto")
    db_sync.commit()

    assert retract_auto_applied_heads(db_sync) == 0
    assert _has_tag(db_sync, lo.id, tag.id)         # switch off → nothing retracted


def test_retract_removes_auto_tags_no_head_stands_behind(db_sync):
    """A dropped head, or one demoted below graduation at the current version,
    never re-scores its auto-tags, so they go. A head on an older embedding
    version keeps its tags until the retrain catches up."""
    ver = _version(db_sync)
    gone = _tag(db_sync, "stockings", TagKind.general)          # head dropped
    demoted = _tag(db_sync, "lactation", TagKind.general)       # not graduated
    _head(db_sync, demoted.id, slot=0, threshold=None, version=ver)
    stale = _tag(db_sync, "glasses", TagKind.general)           # old version
    _head(db_sync, stale.id, slot=0, threshold=0.7, version="older-model")
    a = _img(db_sync, "j" * 64, _emb(0))
    b = _img(db_sync, "k" * 64, _emb(0))
    _apply(db_sync, a.id, gone.id, "head_auto")
    _apply(db_sync, b.id, gone.id, "head_auto")
    db_sync.add(TagPositiveConfirmation(image_record_id=b.id, tag_id=gone.id))
    _apply(db_sync, a.id, demoted.id, "head_auto")
    _apply(db_sync, a.id, stale.id, "head_auto")
    _apply(db_sync, b.id, demoted.id, "manual")
    db_sync.commit()

    assert retract_auto_applied_heads(db_sync) == 2
    assert not _has_tag(db_sync, a.id, gone.id)
    assert not _has_tag(db_sync, a.id, demoted.id)
    assert _has_tag(db_sync, b.id, gone.id)          # confirmed
    assert _has_tag(db_sync, a.id, stale.id)         # older version, left alone
    assert _has_tag(db_sync, b.id, demoted.id)       # manual


def test_retract_removes_a_character_head_tag_from_a_picture_naming_another(db_sync):
    """The sweep no longer gives a picture a second character once a person
    has named one there, and the tags it gave before go, scores notwithstanding,
    so the picture counts as single-character for its CCIP references again.
    Confirmed tags, general tags and pictures with only auto-applied
    characters keep theirs."""
    ver = _version(db_sync)
    bex = _tag(db_sync, "Bex", TagKind.character)
    keit = _tag(db_sync, "Keit", TagKind.character)
    horns = _tag(db_sync, "horns", TagKind.general)
    _head(db_sync, keit.id, slot=0, threshold=0.7, version=ver)
    _head(db_sync, horns.id, slot=0, threshold=0.7, version=ver)
    named = _img(db_sync, "r" * 64, _emb(0))       # scores above: still retracted
    kept = _img(db_sync, "s" * 64, _emb(0))        # Keit confirmed: kept
    auto_only = _img(db_sync, "t" * 64, _emb(0))   # Bex only auto: kept
    _apply(db_sync, named.id, bex.id, "manual")
    _apply(db_sync, named.id, keit.id, "head_auto")
    _apply(db_sync, named.id, horns.id, "head_auto")
    _apply(db_sync, kept.id, bex.id, "ml_accepted")
    _apply(db_sync, kept.id, keit.id, "head_auto")
    db_sync.add(TagPositiveConfirmation(image_record_id=kept.id, tag_id=keit.id))
    _apply(db_sync, auto_only.id, bex.id, "ccip_auto")
    _apply(db_sync, auto_only.id, keit.id, "head_auto")
    db_sync.commit()

    assert retract_auto_applied_heads(db_sync) == 1
    assert not _has_tag(db_sync, named.id, keit.id)
    assert _has_tag(db_sync, named.id, horns.id)
    assert _has_tag(db_sync, named.id, bex.id)
    assert _has_tag(db_sync, kept.id, keit.id)
    assert _has_tag(db_sync, auto_only.id, keit.id)


def test_retract_ccip_auto(db_sync):
    char = _tag(db_sync, "Raven", TagKind.character)
    db_sync.add(CharacterPrototype(tag_id=char.id, ccip_embedding=_ccip(0)))
    hi = _img(db_sync, "f" * 64)              # figure matches prototype → keep
    lo = _img(db_sync, "g" * 64)             # figure orthogonal → retract
    conf = _img(db_sync, "h" * 64)           # orthogonal, CONFIRMED → keep
    man = _img(db_sync, "i" * 64)            # orthogonal, manual → keep
    _figure(db_sync, hi.id, _ccip(0))
    _figure(db_sync, lo.id, _ccip(5))
    _figure(db_sync, conf.id, _ccip(5))
    _figure(db_sync, man.id, _ccip(5))
    _apply(db_sync, hi.id, char.id, "ccip_auto")
    _apply(db_sync, lo.id, char.id, "ccip_auto")
    _apply(db_sync, conf.id, char.id, "ccip_auto")
    _apply(db_sync, man.id, char.id, "manual")
    db_sync.add(TagPositiveConfirmation(image_record_id=conf.id, tag_id=char.id))
    db_sync.commit()

    assert retract_auto_applied_ccip(db_sync) == 1
    assert not _has_tag(db_sync, lo.id, char.id)    # retracted (below threshold)
    assert _has_tag(db_sync, hi.id, char.id)        # kept (match ≥ threshold)
    assert _has_tag(db_sync, conf.id, char.id)      # kept (operator-confirmed)
    assert _has_tag(db_sync, man.id, char.id)       # kept (manual, not auto)


def test_retract_ccip_judges_each_character_on_a_shared_image(db_sync):
    """Two auto-tagged characters on one image are each judged against their
    own prototypes: the one its figure matches stays, the other goes. An image
    with no figure vectors keeps its tag (it can't be judged)."""
    raven = _tag(db_sync, "Raven", TagKind.character)
    robin = _tag(db_sync, "Robin", TagKind.character)
    db_sync.add(CharacterPrototype(tag_id=raven.id, ccip_embedding=_ccip(0)))
    db_sync.add(CharacterPrototype(tag_id=robin.id, ccip_embedding=_ccip(5)))
    both = _img(db_sync, "m" * 64)
    bare = _img(db_sync, "n" * 64)
    _figure(db_sync, both.id, _ccip(0))
    _apply(db_sync, both.id, raven.id, "ccip_auto")
    _apply(db_sync, both.id, robin.id, "ccip_auto")
    _apply(db_sync, bare.id, robin.id, "ccip_auto")
    db_sync.commit()

    assert retract_auto_applied_ccip(db_sync) == 1
    assert _has_tag(db_sync, both.id, raven.id)
    assert not _has_tag(db_sync, both.id, robin.id)
    assert _has_tag(db_sync, bare.id, robin.id)


def test_retract_ccip_removes_tags_of_a_character_with_no_references(db_sync):
    """A character with no prototypes has nothing its auto tags could have
    matched, so they go; a confirmed one stays, and so does every tag of a
    character that still has references."""
    raven = _tag(db_sync, "Raven", TagKind.character)
    ghost = _tag(db_sync, "Ghost", TagKind.character)
    db_sync.add(CharacterPrototype(tag_id=raven.id, ccip_embedding=_ccip(0)))
    a = _img(db_sync, "p" * 64)
    b = _img(db_sync, "q" * 64)
    _figure(db_sync, a.id, _ccip(0))
    _apply(db_sync, a.id, raven.id, "ccip_auto")
    _apply(db_sync, a.id, ghost.id, "ccip_auto")
    _apply(db_sync, b.id, ghost.id, "ccip_auto")
    db_sync.add(TagPositiveConfirmation(image_record_id=b.id, tag_id=ghost.id))
    db_sync.commit()

    assert retract_auto_applied_ccip(db_sync) == 1
    assert not _has_tag(db_sync, a.id, ghost.id)
    assert _has_tag(db_sync, b.id, ghost.id)         # confirmed
    assert _has_tag(db_sync, a.id, raven.id)         # still matches its references


def test_retract_ccip_judges_nothing_while_the_prototype_store_is_empty(db_sync):
    ghost = _tag(db_sync, "Ghost", TagKind.character)
    a = _img(db_sync, "r" * 64)
    _apply(db_sync, a.id, ghost.id, "ccip_auto")
    db_sync.commit()

    assert retract_auto_applied_ccip(db_sync) == 0
    assert _has_tag(db_sync, a.id, ghost.id)
