"""Variant fold: a picture the artist posted again in another post folds
under its earliest copy in the stacked gallery, and nothing else does."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from backend.app.models import Artist, ImageProvenance, ImageRecord, ImageVariant, Post
from backend.app.services.gallery_service import GalleryService
from backend.app.services.variant_fold import Candidate, VariantFoldService, group_variants

_BASE = datetime(2026, 6, 1, tzinfo=UTC)
_rng = random.Random(7)


def _hash() -> int:
    return _rng.getrandbits(256)


def _flip(h: int, bits: int) -> int:
    for b in _rng.sample(range(256), bits):
        h ^= 1 << b
    return h


def _c(iid, h, post, days, w=1000, height=1500):
    return Candidate(iid, h, w, height, post, _BASE + timedelta(days=days))


def test_a_repost_in_a_later_post_folds_under_the_first_copy():
    h = _hash()
    out = group_variants([_c(1, h, post=10, days=0), _c(2, _flip(h, 12), post=11, days=30)])
    assert out == {2: 1}


def test_the_earliest_copy_leads_whatever_the_ids():
    h = _hash()
    out = group_variants([_c(5, h, post=10, days=40), _c(9, _flip(h, 4), post=11, days=1)])
    assert out == {5: 9}


def test_copies_chain_back_to_the_first():
    h = _hash()
    mid = _flip(h, 24)
    out = group_variants([
        _c(1, h, post=10, days=0), _c(2, mid, post=11, days=5), _c(3, _flip(mid, 24), post=12, days=9),
    ])
    assert out == {2: 1, 3: 1}


def test_pictures_of_one_post_do_not_fold():
    h = _hash()
    assert group_variants([_c(1, h, post=10, days=0), _c(2, h, post=10, days=0)]) == {}


def test_a_different_piece_or_a_different_shape_does_not_fold():
    h = _hash()
    assert group_variants([_c(1, h, post=10, days=0), _c(2, _flip(h, 100), post=11, days=3)]) == {}
    assert group_variants([
        _c(1, h, post=10, days=0), _c(2, h, post=11, days=3, w=1500, height=1000),
    ]) == {}


async def _picture(db, artist, post, n, h, days):
    r = ImageRecord(
        path=f"/media/content/fold/{n}.jpg", sha256=f"7{n:063d}", size_bytes=1,
        mime="image/jpeg", width=1000, height=1500, origin="imported_filesystem",
        integrity_status="unknown", primary_post_id=post.id, artist_id=artist.id,
        phash=f"{h:064x}",
    )
    r.effective_date = _BASE + timedelta(days=days)
    r.earliest_post_date = r.effective_date
    db.add(r)
    await db.flush()
    db.add(ImageProvenance(image_record_id=r.id, post_id=post.id))
    return r


async def _seed(db):
    artist = Artist(name="Fold Artist", slug="fold-artist")
    db.add(artist)
    await db.flush()
    posts = []
    for n in range(2):
        p = Post(artist_id=artist.id, external_post_id=f"fold{n}", post_title=f"Fold {n}")
        db.add(p)
        posts.append(p)
    await db.flush()
    h, other = _hash(), _hash()
    first = await _picture(db, artist, posts[0], 1, h, days=0)
    repost = await _picture(db, artist, posts[1], 2, _flip(h, 6), days=60)
    new_piece = await _picture(db, artist, posts[1], 3, other, days=60)
    return artist, posts, first, repost, new_piece


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_fold_records_each_repost_and_the_stacked_gallery_folds_it(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    summary = await VariantFoldService(db).refresh()
    assert summary["written"] >= 1
    rows = (await db.execute(
        ImageVariant.__table__.select().where(ImageVariant.image_id == repost.id)
    )).all()
    assert [(r.image_id, r.lead_id) for r in rows] == [(repost.id, first.id)]

    page = await GalleryService(db).scroll_stacks(cursor=None, limit=10, artist_id=artist.id)
    tiles = {t.id: t for t in page.images}
    assert set(tiles) == {new_piece.id, first.id}
    assert tiles[new_piece.id].stack_ids == (new_piece.id,)
    assert tiles[first.id].stack_ids == (first.id, repost.id)
    assert tiles[first.id].variant_ids == (repost.id,)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_repost_keeps_its_place_when_the_first_copy_is_filtered_out(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    await VariantFoldService(db).refresh()
    page = await GalleryService(db).scroll_stacks(
        cursor=None, limit=10, artist_id=artist.id, date_from=_BASE + timedelta(days=30),
    )
    assert [t.post_id for t in page.images] == [posts[1].id]
    assert set(page.images[0].stack_ids) == {repost.id, new_piece.id}
    assert page.images[0].variant_ids == ()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_refresh_unfolds_a_picture_that_is_no_longer_a_copy(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    svc = VariantFoldService(db)
    await svc.refresh()
    repost.phash = f"{_hash():064x}"
    await db.flush()
    summary = await svc.refresh()
    assert summary["unfolded"] >= 1
    left = (await db.execute(
        ImageVariant.__table__.select().where(ImageVariant.image_id == repost.id)
    )).all()
    assert left == []
