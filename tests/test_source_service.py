import pytest
from sqlalchemy import select

from backend.app.models import Artist, ImageProvenance, ImageRecord, Post, Source
from backend.app.services.source_service import (
    KNOWN_PLATFORMS,
    ArtistNotFoundError,
    SourceService,
)

pytestmark = pytest.mark.integration


async def _artist(db, name="Alice"):
    a = Artist(name=name, slug=name.lower())
    db.add(a)
    await db.flush()
    return a


async def _source_with_content(db, artist):
    """A source under `artist` with one post and one picture it brought in."""
    rec = Source(
        artist_id=artist.id, platform="hentaifoundry",
        url=f"https://www.hentai-foundry.com/user/{artist.slug}/profile",
    )
    db.add(rec)
    await db.flush()
    post = Post(source_id=rec.id, artist_id=artist.id, external_post_id="p1")
    db.add(post)
    img = ImageRecord(
        path=f"/media/content/{artist.slug}/hentaifoundry/1_a_00.jpg",
        sha256=str(artist.id).rjust(64, "0"), size_bytes=1, mime="image/jpeg",
        width=1, height=1, origin="imported_filesystem",
        integrity_status="unknown", artist_id=artist.id,
    )
    db.add(img)
    await db.flush()
    db.add(ImageProvenance(image_record_id=img.id, post_id=post.id, source_id=rec.id))
    await db.commit()
    return rec, post, img


def test_known_platforms_are_the_supported_four():
    assert KNOWN_PLATFORMS == frozenset({
        "patreon", "subscribestar", "hentaifoundry", "discord",
    })


@pytest.mark.asyncio
async def test_reassign_moves_source_posts_images(db):
    old = await _artist(db, "OldOwner")
    new = await _artist(db, "NewOwner")
    rec, post, img = await _source_with_content(db, old)

    out = await SourceService(db).reassign(rec.id, new.id)

    assert out == {"id": rec.id, "artist_id": new.id, "platform": "hentaifoundry"}
    assert (await db.execute(
        select(Source.artist_id).where(Source.id == rec.id)
    )).scalar_one() == new.id
    assert (await db.execute(
        select(Post.artist_id).where(Post.id == post.id)
    )).scalar_one() == new.id
    assert (await db.execute(
        select(ImageRecord.artist_id).where(ImageRecord.id == img.id)
    )).scalar_one() == new.id
    # The old artist is left empty, so it is deleted.
    assert (await db.execute(
        select(Artist).where(Artist.id == old.id)
    )).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_reassign_keeps_nonempty_old_artist(db):
    old = await _artist(db, "OldMulti")
    new = await _artist(db, "NewMulti")
    rec, _post, _img = await _source_with_content(db, old)
    # A second, unrelated picture keeps `old` non-empty after the move.
    db.add(ImageRecord(
        path="/media/content/oldmulti/loose.jpg", sha256="e" * 64, size_bytes=1,
        mime="image/jpeg", width=1, height=1, origin="imported_filesystem",
        integrity_status="unknown", artist_id=old.id,
    ))
    await db.commit()

    await SourceService(db).reassign(rec.id, new.id)

    assert (await db.execute(
        select(Artist).where(Artist.id == old.id)
    )).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_reassign_same_artist_is_noop(db):
    a = await _artist(db, "Solo")
    rec, _post, _img = await _source_with_content(db, a)
    out = await SourceService(db).reassign(rec.id, a.id)
    assert out["artist_id"] == a.id


@pytest.mark.asyncio
async def test_reassign_unknown_target_raises(db):
    a = await _artist(db, "Whom")
    rec, _post, _img = await _source_with_content(db, a)
    with pytest.raises(ArtistNotFoundError):
        await SourceService(db).reassign(rec.id, 999999)


@pytest.mark.asyncio
async def test_reassign_unknown_source_raises(db):
    a = await _artist(db, "Nobody")
    await db.commit()
    with pytest.raises(LookupError):
        await SourceService(db).reassign(999999, a.id)
