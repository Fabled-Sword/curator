"""Saved searches (api/saved_searches.py): a gallery filter kept under a name,
listed with the live count of pictures it matches and how many arrived since
it was last opened; names unique regardless of case; only gallery filter keys
stored; pinned order set by the order route."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from backend.app.models import ImageRecord, SavedSearch, Tag, TagKind
from backend.app.models.tag import image_tag

pytestmark = pytest.mark.integration


async def _img(db, n, created, tag=None):
    rec = ImageRecord(
        path=f"/media/content/saved/{n}.jpg", sha256=f"s{n:063d}",
        size_bytes=1, mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    rec.created_at = created
    rec.effective_date = created
    db.add(rec)
    await db.flush()
    if tag is not None:
        await db.execute(image_tag.insert().values(
            image_record_id=rec.id, tag_id=tag.id, source="manual"))
    return rec


async def _tag(db, name="rain"):
    tag = Tag(name=name, kind=TagKind.general)
    db.add(tag)
    await db.flush()
    return tag


async def _save(client, name, query, **extra):
    return await client.post("/api/saved-searches", json={"name": name, "query": query, **extra})


@pytest.mark.asyncio
async def test_a_saved_search_lists_with_the_count_of_pictures_it_matches(client, db):
    tag = await _tag(db)
    await _img(db, 1, datetime(2020, 1, 1, tzinfo=UTC), tag)
    await _img(db, 2, datetime(2020, 1, 2, tzinfo=UTC), tag)
    await _img(db, 3, datetime(2020, 1, 3, tzinfo=UTC))           # not tagged
    await db.commit()

    resp = await _save(client, "  Rainy days ", {"tag_id": str(tag.id)})
    assert resp.status_code == 201
    made = await resp.get_json()
    assert made["name"] == "Rainy days"
    assert made["pinned"] is True

    rows = await (await client.get("/api/saved-searches")).get_json()
    assert [(r["name"], r["count"], r["query"]) for r in rows] == [
        ("Rainy days", 2, {"tag_id": str(tag.id)}),
    ]


@pytest.mark.asyncio
async def test_new_counts_pictures_added_since_it_was_last_opened(client, db):
    tag = await _tag(db)
    await _img(db, 1, datetime(2020, 1, 1, tzinfo=UTC), tag)
    await _img(db, 2, datetime(2021, 1, 1, tzinfo=UTC), tag)
    await db.commit()
    made = await (await _save(client, "Rain", {"tag_id": str(tag.id)})).get_json()
    await db.execute(
        update(SavedSearch).where(SavedSearch.id == made["id"])
        .values(last_opened_at=datetime(2020, 6, 1, tzinfo=UTC))
    )
    await db.commit()

    rows = await (await client.get("/api/saved-searches")).get_json()
    assert (rows[0]["count"], rows[0]["new"]) == (2, 1)

    assert (await client.post(f"/api/saved-searches/{made['id']}/opened")).status_code == 204
    rows = await (await client.get("/api/saved-searches")).get_json()
    assert (rows[0]["count"], rows[0]["new"]) == (2, 0)


@pytest.mark.asyncio
async def test_names_are_unique_regardless_of_case(client):
    assert (await _save(client, "Rain", {"media": "video"})).status_code == 201
    resp = await _save(client, "rain", {"media": "image"})
    assert resp.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    {},                                  # nothing to search for
    {"post_id": "4"},                    # a post being viewed isn't a search
    {"tag_id": "abc"},                   # the gallery's parser refuses it
    {"date_from": "yesterday"},
    {"similar_to": "x"},
    {"media": 3},
])
async def test_only_a_valid_gallery_filter_is_saved(client, query):
    resp = await _save(client, "Bad", query)
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_a_description_search_saves_without_a_count(client):
    made = await (await _save(client, "Umbrellas", {"describe": "red umbrella"})).get_json()
    assert made["count"] is None and made["new"] is None


@pytest.mark.asyncio
async def test_or_groups_are_kept_as_a_list(client, db):
    a, b = await _tag(db, "a"), await _tag(db, "b")
    await _img(db, 1, datetime(2020, 1, 1, tzinfo=UTC), a)
    await _img(db, 2, datetime(2020, 1, 2, tzinfo=UTC), b)
    await db.commit()
    made = await (await _save(client, "A or B", {"tag_or": [f"{a.id},{b.id}"]})).get_json()
    assert made["query"] == {"tag_or": [f"{a.id},{b.id}"]}
    assert made["count"] == 2


@pytest.mark.asyncio
async def test_rename_unpin_reorder_and_delete(client):
    one = await (await _save(client, "One", {"media": "image"})).get_json()
    two = await (await _save(client, "Two", {"media": "video"})).get_json()

    resp = await client.patch(f"/api/saved-searches/{one['id']}", json={"name": "Two"})
    assert resp.status_code == 409
    resp = await client.patch(
        f"/api/saved-searches/{one['id']}", json={"name": "Pictures", "pinned": False},
    )
    assert resp.status_code == 200
    assert (await resp.get_json())["pinned"] is False

    resp = await client.post("/api/saved-searches/order", json={"ids": [two["id"], one["id"]]})
    assert resp.status_code == 204
    rows = await (await client.get("/api/saved-searches")).get_json()
    assert [r["name"] for r in rows] == ["Two", "Pictures"]

    assert (await client.delete(f"/api/saved-searches/{two['id']}")).status_code == 204
    rows = await (await client.get("/api/saved-searches")).get_json()
    assert [r["name"] for r in rows] == ["Pictures"]
    assert (await client.delete(f"/api/saved-searches/{two['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_each_account_has_its_own_saved_searches(client, client_as):
    """Saved searches belong to the account that saved them: another account
    neither lists them nor changes them, and their ids answer 404 so they
    don't show whether a search exists. Any account may keep its own."""
    mine = await (await _save(client, "Rain", {"media": "image"})).get_json()

    async with client_as("viewer") as viewer:
        assert await (await viewer.get("/api/saved-searches")).get_json() == []
        theirs = await _save(viewer, "rain", {"media": "video"})
        assert theirs.status_code == 201
        theirs = await theirs.get_json()
        assert [r["name"] for r in await (await viewer.get("/api/saved-searches")).get_json()] \
            == ["rain"]

        url = f"/api/saved-searches/{mine['id']}"
        assert (await viewer.patch(url, json={"name": "Taken"})).status_code == 404
        assert (await viewer.post(f"{url}/opened")).status_code == 404
        assert (await viewer.delete(url)).status_code == 404
        order = await viewer.post("/api/saved-searches/order", json={"ids": [mine["id"]]})
        assert order.status_code == 204

    rows = await (await client.get("/api/saved-searches")).get_json()
    assert [(r["id"], r["name"], r["position"]) for r in rows] == [
        (mine["id"], "Rain", mine["position"]),
    ]
    other = f"/api/saved-searches/{theirs['id']}"
    assert (await client.delete(other)).status_code == 404
