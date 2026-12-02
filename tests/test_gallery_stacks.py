"""Stacked gallery pages: each post's pictures fold into one tile, pages
count tiles, and a post is never split across two pages."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.models import Artist, ArtistVisit, ImageProvenance, ImageRecord, Post
from backend.app.services.gallery_service import GalleryService, _stack_runs

_BASE = datetime(2026, 6, 1, tzinfo=UTC)


def _rows(*posts):
    """(id, post_id, eff) rows in gallery order, one id per picture."""
    out, iid = [], 0
    for n, post in enumerate(posts):
        for _ in range(post[1]):
            iid += 1
            out.append((iid, post[0], _BASE - timedelta(hours=n)))
    return out


def test_a_posts_pictures_make_one_tile_and_loose_pictures_their_own():
    rows = _rows((10, 3), (None, 1), (None, 1), (11, 2))
    runs, more = _stack_runs(rows, limit=10, full=False)
    assert [len(r) for r in runs] == [3, 1, 1, 2]
    assert more is False


def test_tiles_beyond_the_limit_mean_another_page():
    rows = _rows((10, 2), (11, 2), (12, 2))
    runs, more = _stack_runs(rows, limit=2, full=False)
    assert [r[0][1] for r in runs] == [10, 11]
    assert more is True


def test_a_post_cut_off_by_the_read_waits_for_the_next_page():
    rows = _rows((10, 2), (11, 5))[:4]  # the read stopped inside post 11
    runs, more = _stack_runs(rows, limit=5, full=True)
    assert [r[0][1] for r in runs] == [10]
    assert more is True


def test_one_post_larger_than_the_read_still_comes_back():
    rows = _rows((10, 9))[:6]
    runs, more = _stack_runs(rows, limit=5, full=True)
    assert [len(r) for r in runs] == [6]
    assert more is True


async def _seed(db):
    artist = Artist(name="Stack Artist", slug="stack-artist")
    db.add(artist)
    await db.flush()
    seq = 0
    posts = []
    for n, size in enumerate((3, 1, 4)):
        p = Post(artist_id=artist.id, external_post_id=f"st{n}", post_title=f"Post {n}")
        db.add(p)
        await db.flush()
        posts.append(p)
        for _ in range(size):
            seq += 1
            r = ImageRecord(
                path=f"/media/content/stack/{n}_{seq}.jpg", sha256=f"5{seq:063d}",
                size_bytes=1, mime="image/jpeg", width=100, height=150,
                origin="imported_filesystem", integrity_status="unknown",
                primary_post_id=p.id, artist_id=artist.id,
            )
            r.effective_date = _BASE - timedelta(days=n)
            r.earliest_post_date = r.effective_date
            db.add(r)
            await db.flush()
            # The artist view finds pictures through their post's provenance.
            db.add(ImageProvenance(image_record_id=r.id, post_id=p.id))
    # A picture with no post: not in the artist's view (it has no
    # provenance), but there in the whole gallery as a tile of its own.
    seq += 1
    loose = ImageRecord(
        path="/media/content/stack/loose.jpg", sha256=f"5{seq:063d}",
        size_bytes=1, mime="image/jpeg", origin="imported_filesystem",
        integrity_status="unknown", artist_id=artist.id,
    )
    loose.effective_date = _BASE - timedelta(days=10)
    loose.earliest_post_date = loose.effective_date
    db.add(loose)
    await db.flush()
    return artist, posts


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_stacked_page_shows_each_post_once_with_its_pictures(db):
    artist, posts = await _seed(db)
    svc = GalleryService(db)
    page = await svc.scroll_stacks(cursor=None, limit=10, artist_id=artist.id)
    assert [i.post_id for i in page.images] == [posts[0].id, posts[1].id, posts[2].id]
    assert [len(i.stack_ids) for i in page.images] == [3, 1, 4]
    assert page.images[0].id == page.images[0].stack_ids[0]
    assert page.next_cursor is None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stacked_pages_count_tiles_and_never_split_a_post(db):
    artist, posts = await _seed(db)
    svc = GalleryService(db)
    first = await svc.scroll_stacks(cursor=None, limit=2, artist_id=artist.id)
    assert [i.post_id for i in first.images] == [posts[0].id, posts[1].id]
    second = await svc.scroll_stacks(cursor=first.next_cursor, limit=2, artist_id=artist.id)
    assert [i.post_id for i in second.images] == [posts[2].id]
    assert len(second.images[0].stack_ids) == 4
    assert second.next_cursor is None
    seen = [i for page in (first, second) for img in page.images for i in img.stack_ids]
    assert len(seen) == len(set(seen)) == 8


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pictures_that_arrived_since_the_artists_last_visit_are_new(db):
    artist, posts = await _seed(db)
    imgs = list((await db.execute(
        ImageRecord.__table__.select().where(ImageRecord.artist_id == artist.id)
        .order_by(ImageRecord.id)
    )).all())
    seen_at = _BASE + timedelta(days=1)
    for n, row in enumerate(imgs):
        await db.execute(
            ImageRecord.__table__.update().where(ImageRecord.id == row.id)
            .values(created_at=seen_at + timedelta(hours=1 if n == 0 else -1))
        )
    db.add(ArtistVisit(artist_id=artist.id, last_viewed_at=seen_at))
    await db.flush()
    svc = GalleryService(db)
    flat = await svc.scroll(cursor=None, limit=20, artist_id=artist.id)
    assert {i.id for i in flat.images if i.is_new} == {imgs[0].id}
    stacked = await svc.scroll_stacks(cursor=None, limit=20, artist_id=artist.id)
    assert [i.post_id for i in stacked.images if i.is_new] == [posts[0].id]
