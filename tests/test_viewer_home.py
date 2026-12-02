"""A viewer's home (api/home.py) and Settings › People's summary of what
viewers can see (GET /api/people/releases): the artists and collections that
opened to an account most recently come first; one not yet open, one opened
only to others, or one with no picture the account sees is left out."""

import pytest

from backend.app.models import Artist
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration

EARLIER = "2026-01-01T00:00:00+00:00"
LATER_ON = "2026-02-01T00:00:00+00:00"
FUTURE = "2999-01-01T00:00:00+00:00"


async def _artist(db, name: str) -> Artist:
    artist = Artist(name=name, slug=name)
    db.add(artist)
    await db.flush()
    return artist


async def _release_artist(client, artist: Artist, releases: list[dict]):
    resp = await client.put(f"/api/artists/{artist.id}/releases", json={"releases": releases})
    assert resp.status_code == 200, await resp.get_json()


async def _collection(client, name: str, image_ids: list[int], releases: list[dict]) -> int:
    made = await (await client.post("/api/collections", json={"name": name})).get_json()
    added = await client.post(f"/api/collections/{made['id']}/images", json={
        "image_ids": image_ids,
    })
    assert added.status_code == 200, await added.get_json()
    shared = await client.put(f"/api/collections/{made['id']}/sharing", json={
        "releases": releases,
    })
    assert shared.status_code == 200, await shared.get_json()
    return made["id"]


async def _home(c) -> tuple[list[str], list[str], dict]:
    body = await (await c.get("/api/home")).get_json()
    counts = {a["name"]: a["count"] for a in body["artists"] + body["collections"]}
    return [a["name"] for a in body["artists"]], [c["name"] for c in body["collections"]], counts


@pytest.mark.asyncio
async def test_home_lists_what_opened_to_the_account_newest_first(client, client_as, db):
    older, newer, later, hushed = [
        await _artist(db, n) for n in ("older", "newer", "later", "hushed")
    ]
    shown = await _img(db, "a" * 64, artist_id=older.id)
    await _img(db, "b" * 64, artist_id=newer.id)
    await _img(db, "c" * 64, artist_id=newer.id, kept_from_viewers=True)
    await _img(db, "d" * 64, artist_id=later.id)
    await _img(db, "e" * 64, artist_id=hushed.id, kept_from_viewers=True)
    loose = await _img(db, "f" * 64)
    await db.commit()

    await _release_artist(client, older, [{"everyone": True, "available_from": EARLIER}])
    await _release_artist(client, newer, [{"everyone": True, "available_from": LATER_ON}])
    await _release_artist(client, later, [{"everyone": True, "available_from": FUTURE}])
    await _release_artist(client, hushed, [{"everyone": True, "available_from": EARLIER}])
    group = (await (await client.post(
        "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]
    await _collection(client, "Sketches", [loose.id, shown.id], [{"group_id": group["id"]}])

    async with client_as("viewer") as patron, client_as("viewer") as other:
        me = (await (await patron.get("/api/auth/me")).get_json())["account"]["id"]
        put = await client.put(
            f"/api/people/groups/{group['id']}/members", json={"user_ids": [me]},
        )
        assert put.status_code == 200, await put.get_json()

        artists, collections, counts = await _home(patron)
        assert artists == ["newer", "older"], (
            "newest first; not before its date; not when every picture is kept"
        )
        assert counts["newer"] == 1, "a kept picture isn't counted"
        assert collections == ["Sketches"] and counts["Sketches"] == 2
        artists, collections, _ = await _home(other)
        assert (artists, collections) == (["newer", "older"], []), "a group's release is its own"

        assert (await patron.get("/api/people/releases")).status_code == 403

    summary = await (await client.get("/api/people/releases")).get_json()
    assert [a["name"] for a in summary["artists"]] == ["hushed", "later", "newer", "older"]
    assert [c["name"] for c in summary["collections"]] == ["Sketches"]
    assert summary["collections"][0]["releases"] == [
        {"group_id": group["id"], "name": "Patrons",
         "available_from": summary["collections"][0]["releases"][0]["available_from"]},
    ]
    assert summary["posts"] == [] and summary["kept_pictures"] == 2


@pytest.mark.asyncio
async def test_a_post_in_the_feed_carries_the_opening_of_its_text(client):
    made = await (await client.post("/api/posts", json={
        "title": "Notes", "body": "A **bold** start with [a link](https://example.com).",
    })).get_json()
    listed = await (await client.get("/api/posts")).get_json()
    row = next(p for p in listed["posts"] if p["id"] == made["id"])
    assert row["excerpt"] == "A bold start with a link."
