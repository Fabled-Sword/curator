"""Locked pages in a series (services/series_service.py): a page a viewer
hasn't been given yet is shown in its place as a blurred copy, with nothing
that says which picture it is; a chapter of only such pages is a locked
chapter; a series of only such pages is still listed, with a blurred cover.
A series that skips locked pages, by its own choice or the site default,
leaves them out as if they weren't there."""

import io
from datetime import UTC, datetime

import pytest
from PIL import Image

from backend.app.models import Artist, ImageRecord, TagKind
from backend.app.services import locked_preview
from backend.app.services.series_service import SeriesService
from backend.app.services.tag_service import TagService

pytestmark = pytest.mark.integration


@pytest.fixture
def blur_dirs(tmp_path, monkeypatch):
    """Thumbnail and blurred-copy folders for the blurred copies."""
    thumbs, locked = tmp_path / "thumbs", tmp_path / "locked"
    thumbs.mkdir()
    monkeypatch.setattr(locked_preview, "THUMBS_DIR", thumbs)
    monkeypatch.setattr(locked_preview, "LOCKED_DIR", locked)
    return thumbs


async def _artist(db, name: str) -> Artist:
    artist = Artist(name=name, slug=name)
    db.add(artist)
    await db.flush()
    return artist


def _checkerboard() -> Image.Image:
    """Black and white pixels in turn: detail a blur must leave nothing of,
    and that any copy made without one keeps."""
    picture = Image.new("RGB", (200, 300))
    picture.putdata([
        (255, 255, 255) if (x + y) % 2 else (0, 0, 0)
        for y in range(300) for x in range(200)
    ])
    return picture


async def _img(db, name: str, artist: Artist, thumbs=None, **kw) -> ImageRecord:
    """A picture whose path and sha256 carry `name`, so an answer that hands
    either out contains it. With `thumbs`, it gets a real thumbnail there."""
    sha = (name * 64)[:64]
    rec = ImageRecord(
        path=f"/media/content/{name}/{name}.jpg", sha256=sha, size_bytes=1,
        mime="image/jpeg", width=200, height=300, origin="imported_filesystem",
        integrity_status="unknown", artist_id=artist.id, **kw,
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    if thumbs is not None:
        thumb = thumbs / sha[:3] / f"{sha}.jpg"
        thumb.parent.mkdir(exist_ok=True)
        # PNG data, so no JPEG smoothing softens the squares beforehand;
        # Pillow reads a file by its content, not its name.
        _checkerboard().save(thumb, "PNG")
    return rec


async def _series(db, name: str, image_ids: list[int]) -> int:
    tag = await TagService(db).find_or_create(name, TagKind.series)
    await SeriesService(db).add_images(tag.id, image_ids)
    await db.commit()
    return tag.id


async def _release(client, artist: Artist):
    resp = await client.put(
        f"/api/artists/{artist.id}/releases", json={"releases": [{"everyone": True}]},
    )
    assert resp.status_code == 200, await resp.get_json()


async def _pages(c, sid):
    resp = await c.get(f"/api/series/{sid}/pages")
    return resp.status_code, await resp.get_json()


async def _mixed(db, client, thumbs=None):
    """A series of four pages: two by a released artist around one by an
    unreleased artist, then one kept from viewers. Returns (series id,
    released, unreleased, kept)."""
    shown, waiting = await _artist(db, "shown"), await _artist(db, "waiting")
    p1 = await _img(db, "openone", shown)
    p2 = await _img(db, "hiddenpic", waiting, thumbs)
    p3 = await _img(db, "opentwo", shown)
    p4 = await _img(db, "keptpic", shown, kept_from_viewers=True)
    sid = await _series(db, "Saga", [p1.id, p2.id, p3.id, p4.id])
    await _release(client, shown)
    return sid, (p1, p3), p2, p4


@pytest.mark.asyncio
async def test_a_page_not_given_yet_is_a_locked_page_that_names_no_picture(
    client, client_as, db,
):
    sid, (p1, p3), hidden, _kept = await _mixed(db, client)
    async with client_as("viewer") as viewer:
        resp = await viewer.get(f"/api/series/{sid}/pages")
        body = await resp.get_json()
        raw = await resp.get_data(as_text=True)
    assert [(p["locked"], p.get("image_id"), p["position"]) for p in body["pages"]] == [
        (False, p1.id, 1), (True, None, 2), (False, p3.id, 3),
    ], "the kept picture is not there at all; the unreleased one is locked in its place"
    locked = body["pages"][1]
    assert set(locked) == {"locked", "position", "page_number", "blur_url"}
    assert locked["blur_url"] == f"/api/series/{sid}/locked/2"
    assert "hiddenpic" not in raw and str(hidden.id) not in [
        str(p.get("image_id")) for p in body["pages"]
    ]
    assert (body["page_count"], body["locked_count"]) == (3, 1)
    assert "locked_pages" not in body, "a viewer isn't told the series' setting"


@pytest.mark.asyncio
async def test_editors_see_every_page_and_the_series_setting(client, db):
    sid, (p1, p3), hidden, kept = await _mixed(db, client)
    status, body = await _pages(client, sid)
    assert status == 200
    assert [p["image_id"] for p in body["pages"]] == [p1.id, hidden.id, p3.id, kept.id]
    assert not any(p["locked"] for p in body["pages"])
    assert body["locked_pages"] == {"series": None, "site_default": "show"}


@pytest.mark.asyncio
async def test_a_series_that_skips_locked_pages_leaves_them_out(client, client_as, db):
    sid, (p1, p3), _hidden, _kept = await _mixed(db, client)
    resp = await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": "skip"})
    assert resp.status_code == 200
    async with client_as("viewer") as viewer:
        _status, body = await _pages(viewer, sid)
        assert [p["image_id"] for p in body["pages"]] == [p1.id, p3.id]
        assert (await viewer.get(f"/api/series/{sid}/locked/2")).status_code == 404
    _status, body = await _pages(client, sid)
    assert body["locked_pages"]["series"] == "skip"


@pytest.mark.asyncio
async def test_the_site_default_applies_until_a_series_chooses(client, client_as, db):
    sid, (p1, p3), _hidden, _kept = await _mixed(db, client)
    resp = await client.patch("/api/settings/import", json={"series_show_locked_pages": False})
    assert resp.status_code == 200
    async with client_as("viewer") as viewer:
        _status, body = await _pages(viewer, sid)
        assert [p["locked"] for p in body["pages"]] == [False, False]

    await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": "show"})
    async with client_as("viewer") as viewer:
        _status, body = await _pages(viewer, sid)
        assert [p["locked"] for p in body["pages"]] == [False, True, False]

    await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": None})
    async with client_as("viewer") as viewer:
        _status, body = await _pages(viewer, sid)
        assert [p["locked"] for p in body["pages"]] == [False, False], "back to the default"


@pytest.mark.asyncio
async def test_the_setting_takes_only_show_skip_or_null_and_only_from_an_editor(
    client, client_as, db,
):
    sid, *_ = await _mixed(db, client)
    bad = await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": "blur"})
    assert bad.status_code == 400
    assert (await client.put(f"/api/series/{sid}/locked-pages", json={})).status_code == 400
    bad = await client.patch("/api/settings/import", json={"series_show_locked_pages": "yes"})
    assert bad.status_code == 400
    async with client_as("viewer") as viewer:
        resp = await viewer.put(
            f"/api/series/{sid}/locked-pages", json={"locked_pages": "skip"},
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_a_chapter_of_only_locked_pages_is_a_locked_chapter(client, client_as, db):
    shown, waiting = await _artist(db, "shown"), await _artist(db, "waiting")
    a = await _img(db, "chapone", shown)
    b = await _img(db, "chaptwoa", waiting)
    c = await _img(db, "chaptwob", waiting)
    sid = await _series(db, "Chapters", [a.id, b.id, c.id])
    svc = SeriesService(db)
    await svc.create_divider(sid, a.id, title="Beginning")
    await svc.create_divider(sid, b.id, title="Still to come")
    await db.commit()
    await _release(client, shown)
    async with client_as("viewer") as viewer:
        _status, body = await _pages(viewer, sid)
    chapters = [
        (d["title"], d["anchor_image_id"], d["anchor_position"], d["page_count"], d["locked"])
        for d in body["dividers"]
    ]
    assert chapters == [
        ("Beginning", a.id, 1, 1, False),
        ("Still to come", None, 2, 2, True),
    ]


@pytest.mark.asyncio
async def test_a_series_of_only_locked_pages_is_listed_with_a_blurred_cover(
    client, client_as, db,
):
    waiting = await _artist(db, "waitingartist")
    p1 = await _img(db, "lockedone", waiting)
    p2 = await _img(db, "lockedtwo", waiting)
    sid = await _series(db, "Coming soon", [p1.id, p2.id])
    async with client_as("viewer") as viewer:
        resp = await viewer.get("/api/series")
        raw = await resp.get_data(as_text=True)
        cards = (await resp.get_json())["series"]
        assert [(s["name"], s["page_count"], s["total_pages"], s["cover_locked"])
                for s in cards] == [("Coming soon", 0, 2, True)]
        assert cards[0]["cover_thumbnail_url"] == f"/api/series/{sid}/locked/1"
        # A viewer with nothing of an artist's isn't told the artist's name.
        assert cards[0]["artist_name"] is None and "waitingartist" not in raw
        assert "lockedone" not in raw

    await client.put(f"/api/series/{sid}/locked-pages", json={"locked_pages": "skip"})
    async with client_as("viewer") as viewer:
        assert (await (await viewer.get("/api/series")).get_json())["series"] == []
        assert (await viewer.get(f"/api/series/{sid}/pages")).status_code == 404


@pytest.mark.asyncio
async def test_the_blurred_copy_is_sent_only_for_a_page_locked_for_the_asker(
    client, client_as, db, blur_dirs,
):
    sid, *_ = await _mixed(db, client, thumbs=blur_dirs)
    async with client_as("viewer") as viewer:
        resp = await viewer.get(f"/api/series/{sid}/locked/2")
        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "image/jpeg"
        data = await resp.get_data()
        # Pages it can open, and positions past the end, are 'not found'.
        for position in (1, 3, 4, 0, 99):
            assert (await viewer.get(f"/api/series/{sid}/locked/{position}")).status_code == 404
    # Nothing is locked for an editor.
    assert (await client.get(f"/api/series/{sid}/locked/2")).status_code == 404

    with Image.open(io.BytesIO(data)) as blurred:
        assert blurred.width == locked_preview.OUT_PX
        low, high = blurred.convert("L").getextrema()
    # The thumbnail is black and white squares; the copy keeps none of them,
    # only their average grey.
    assert high - low < 40, (low, high)
