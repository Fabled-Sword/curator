"""Each account's place in a series: saved as the reader turns pages, opened on
when the series is opened again, kept per account, and only for series the
account can see."""

import pytest

from backend.app.models import ImageRecord, TagKind
from backend.app.services.series_service import SeriesService
from backend.app.services.tag_service import TagService

pytestmark = pytest.mark.integration


async def _series(db, pages=3):
    """A series with `pages` placed pages; returns (series id, image ids)."""
    tag = await TagService(db).find_or_create("Volume", TagKind.series)
    ids = []
    for n in range(pages):
        rec = ImageRecord(
            path=f"/media/content/prog{n}.png", sha256=f"{n + 700:064d}",
            size_bytes=1, mime="image/png", origin="uploaded",
        )
        db.add(rec)
        await db.flush()
        ids.append(rec.id)
    await SeriesService(db).add_images(tag.id, ids)
    await db.commit()
    return tag.id, ids


async def _progress(client, sid):
    resp = await client.get(f"/api/series/{sid}/progress")
    assert resp.status_code == 200
    return await resp.get_json()


async def _save(client, sid, image_id):
    return await client.put(f"/api/series/{sid}/progress", json={"image_id": image_id})


@pytest.mark.asyncio
async def test_a_series_not_read_yet_has_no_place(client, db):
    sid, _ = await _series(db)
    body = await _progress(client, sid)
    assert body["page"] is None
    assert body["image_id"] is None
    assert body["page_count"] == 3


@pytest.mark.asyncio
async def test_the_saved_page_is_where_the_series_opens(client, db):
    sid, ids = await _series(db)
    resp = await _save(client, sid, ids[1])
    assert resp.status_code == 200
    assert (await resp.get_json())["page"] == 2
    body = await _progress(client, sid)
    assert (body["page"], body["image_id"]) == (2, ids[1])

    # A later page replaces it; there is one place per series.
    await _save(client, sid, ids[2])
    assert (await _progress(client, sid))["page"] == 3


@pytest.mark.asyncio
async def test_each_account_keeps_its_own_place(client, client_as, db):
    sid, ids = await _series(db)
    await _save(client, sid, ids[2])
    async with client_as("editor") as editor:
        assert (await _progress(editor, sid))["page"] is None
        await _save(editor, sid, ids[0])
        assert (await _progress(editor, sid))["page"] == 1
    assert (await _progress(client, sid))["page"] == 3


@pytest.mark.asyncio
async def test_the_place_follows_its_picture_when_the_series_is_reordered(client, db):
    sid, ids = await _series(db)
    await _save(client, sid, ids[1])
    resp = await client.post(
        f"/api/series/{sid}/pages/number", json={"image_id": ids[1], "page_number": 0},
    )
    assert resp.status_code == 200
    body = await _progress(client, sid)
    assert (body["page"], body["image_id"]) == (1, ids[1])


@pytest.mark.asyncio
async def test_a_picture_outside_the_series_is_refused(client, db):
    sid, _ = await _series(db)
    other = ImageRecord(
        path="/media/content/elsewhere.png", sha256=f"{999:064d}",
        size_bytes=1, mime="image/png", origin="uploaded",
    )
    db.add(other)
    await db.commit()
    assert (await _save(client, sid, other.id)).status_code == 400
    assert (await client.put(f"/api/series/{sid}/progress", json={})).status_code == 400


@pytest.mark.asyncio
async def test_a_viewer_saves_no_place_on_a_page_it_cannot_open(client, client_as, db):
    sid, ids = await _series(db)
    async with client_as("viewer") as viewer:
        # Every page is locked for it: the series opens, showing them
        # blurred, but there is no page it can keep its place on.
        body = await _progress(viewer, sid)
        assert (body["page"], body["page_count"]) == (None, 3)
        assert (await _save(viewer, sid, ids[0])).status_code == 400

    # A series that skips locked pages is one it doesn't know of.
    resp = await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": "skip"})
    assert resp.status_code == 200
    async with client_as("viewer") as viewer:
        assert (await viewer.get(f"/api/series/{sid}/progress")).status_code == 404
        assert (await _save(viewer, sid, ids[0])).status_code == 404


@pytest.mark.asyncio
async def test_the_series_list_carries_the_accounts_place(client, db):
    sid, ids = await _series(db)
    await _save(client, sid, ids[1])
    resp = await client.get("/api/series")
    rows = {s["id"]: s for s in (await resp.get_json())["series"]}
    assert rows[sid]["progress_page"] == 2


@pytest.mark.asyncio
async def test_the_place_survives_its_picture_leaving_the_series(client, db):
    sid, ids = await _series(db)
    await _save(client, sid, ids[2])
    resp = await client.post(f"/api/series/{sid}/pages/remove", json={"image_ids": [ids[2]]})
    assert resp.status_code == 200
    # Page 3 is gone, so it opens on the last page there is.
    body = await _progress(client, sid)
    assert (body["page"], body["image_id"]) == (2, ids[1])
