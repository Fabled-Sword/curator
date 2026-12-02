"""The gallery's collection filter (collection_id): only pictures in the
collection, composed with the other filters, in the scroll, the count a saved
search shows, and the related tags."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.models import Collection, ImageRecord, Tag, TagKind, collection_image
from backend.app.models.tag import image_tag
from backend.app.services.gallery_service import GalleryService

pytestmark = pytest.mark.integration


async def _img(db, n, mime="image/jpeg"):
    rec = ImageRecord(
        path=f"/media/content/cf/{n}.jpg", sha256=f"f{n:063d}",
        size_bytes=1, mime=mime, width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC) - timedelta(minutes=n)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


async def _collection(db, name, images):
    c = Collection(name=name, slug=name.lower())
    db.add(c)
    await db.flush()
    for img in images:
        await db.execute(collection_image.insert().values(
            collection_id=c.id, image_record_id=img.id))
    return c


@pytest.mark.asyncio
async def test_scroll_shows_only_the_collection(db):
    a, b, _c = await _img(db, 1), await _img(db, 2), await _img(db, 3)
    memes = await _collection(db, "Memes", [a, b])
    page = await GalleryService(db).scroll(cursor=None, limit=10, collection_id=memes.id)
    assert sorted(i.id for i in page.images) == sorted([a.id, b.id])


@pytest.mark.asyncio
async def test_the_collection_composes_with_other_filters(db):
    pic = await _img(db, 1)
    clip = await _img(db, 2, mime="video/mp4")
    refs = await _collection(db, "Refs", [pic, clip])
    total, _new = await GalleryService(db).count(collection_id=refs.id, media_type="video")
    assert total == 1


@pytest.mark.asyncio
async def test_related_tags_stay_inside_the_collection(db):
    a, b = await _img(db, 1), await _img(db, 2)
    cat = Tag(name="cat", kind=TagKind.general)
    db.add(cat)
    await db.flush()
    for img in (a, b):
        await db.execute(image_tag.insert().values(
            image_record_id=img.id, tag_id=cat.id, source="manual"))
    for n in range(3, 12):  # a library where cats are otherwise absent
        await _img(db, n)
    memes = await _collection(db, "Memes", [a, b])
    rel = await GalleryService(db).related_tags(collection_id=memes.id)
    assert rel.counted == 2
    assert [(t.name, t.count) for t in rel.tags] == [("cat", 2)]


@pytest.mark.asyncio
async def test_the_scroll_route_takes_collection_id(client, db):
    a, _b = await _img(db, 1), await _img(db, 2)
    memes = await _collection(db, "Memes", [a])
    # The signed-in admin's own collection, so the route lets them see it.
    memes.user_id = (await (await client.get("/api/auth/me")).get_json())["account"]["id"]
    await db.commit()
    body = await (await client.get(f"/api/gallery/scroll?collection_id={memes.id}")).get_json()
    assert [i["id"] for i in body["images"]] == [a.id]
    assert (await client.get("/api/gallery/scroll?collection_id=x")).status_code == 400
