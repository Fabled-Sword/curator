"""Releasing an artist's pictures to audiences from a date, and keeping a
picture from viewers (api/artists.py, api/gallery.py). Only accounts that
curate set either; nothing here filters what viewers see yet."""

from datetime import UTC, datetime

import pytest

from backend.app.models import ImageRecord

pytestmark = pytest.mark.integration

LATER = "2999-01-01T00:00:00+00:00"


async def _artist(client, name: str) -> int:
    return (await (await client.post("/api/artists", json={"name": name})).get_json())["id"]


async def _img(db, n: int) -> ImageRecord:
    rec = ImageRecord(
        path=f"/media/content/rel/{n}.jpg", sha256=f"r{n:063d}",
        size_bytes=1, mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


@pytest.mark.asyncio
async def test_an_artist_is_released_to_a_group_first_and_everyone_later(client, client_as):
    aid = await _artist(client, "Ink Fox")
    group = (await (await client.post(
        "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]
    put = await client.put(f"/api/artists/{aid}/releases", json={"releases": [
        {"everyone": True, "available_from": LATER},
        {"group_id": group["id"]},
    ]})
    assert put.status_code == 200
    got = (await (await client.get(f"/api/artists/{aid}/releases")).get_json())["releases"]
    assert [("group_id" in r, r.get("everyone", False)) for r in got] == [
        (True, False), (False, True),
    ], "earliest first: the group now, everyone later"
    assert got[1]["available_from"].startswith("2999-01-01")

    cards = (await (await client.get("/api/artists/directory")).get_json())["cards"]
    assert [len(c["releases"]) for c in cards if c["id"] == aid] == [2]

    async with client_as("viewer") as viewer:
        assert (await viewer.get(f"/api/artists/{aid}/releases")).status_code == 403
        assert (await viewer.put(
            f"/api/artists/{aid}/releases", json={"releases": []})).status_code == 403
        seen = (await (await viewer.get("/api/artists/directory")).get_json())["cards"]
        assert all("releases" not in c for c in seen), "only editors read who it's released to"

    cleared = await client.put(f"/api/artists/{aid}/releases", json={"releases": []})
    assert (await cleared.get_json())["releases"] == []


@pytest.mark.asyncio
async def test_releasing_several_artists_at_once(client):
    a, b = await _artist(client, "One"), await _artist(client, "Two")
    resp = await client.post("/api/artists/releases", json={
        "artist_ids": [a, b, a], "releases": [{"everyone": True}],
    })
    assert resp.status_code == 200
    body = await resp.get_json()
    assert [x["id"] for x in body["artists"]] == [a, b]
    assert all(x["releases"][0]["everyone"] for x in body["artists"])

    missing = await client.post("/api/artists/releases", json={
        "artist_ids": [a, 999_999], "releases": [{"everyone": True}],
    })
    assert missing.status_code == 404
    for bad in ({"artist_ids": []}, {"artist_ids": ["1"]}, {"artist_ids": [a], "releases": [{}]}):
        assert (await client.post("/api/artists/releases", json=bad)).status_code == 400, bad


@pytest.mark.asyncio
async def test_a_picture_is_kept_from_viewers_and_let_back(client, client_as, db):
    one, two = await _img(db, 1), await _img(db, 2)
    await db.commit()
    url = "/api/gallery/kept-from-viewers"
    resp = await client.post(url, json={"image_ids": [one.id, two.id], "kept": True})
    assert (await resp.get_json())["changed"] == 2
    detail = await (await client.get(f"/api/gallery/image/{one.id}")).get_json()
    assert detail["kept_from_viewers"] is True
    again = await client.post(url, json={"image_ids": [one.id], "kept": True})
    assert (await again.get_json())["changed"] == 0
    back = await client.post(url, json={"image_ids": [one.id], "kept": False})
    assert (await back.get_json())["changed"] == 1

    for bad in ({"image_ids": [one.id]}, {"image_ids": [], "kept": True},
                {"image_ids": [True], "kept": True}, {"image_ids": [one.id], "kept": "yes"}):
        assert (await client.post(url, json=bad)).status_code == 400, bad
    async with client_as("viewer") as viewer:
        assert (await viewer.post(
            url, json={"image_ids": [one.id], "kept": False})).status_code == 403
