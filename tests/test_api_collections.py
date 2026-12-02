"""Collections API (api/collections.py): create, list with count and cover,
rename, delete without touching pictures, and add or remove pictures in bulk.
Names are unique regardless of case; two names with the same slug get
distinct folder names."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from backend.app.models import ImageRecord

pytestmark = pytest.mark.integration


async def _img(db, n):
    rec = ImageRecord(
        path=f"/media/content/coll/{n}.jpg", sha256=f"c{n:063d}",
        size_bytes=1, mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


async def _make(client, name, **extra):
    return await client.post("/api/collections", json={"name": name, **extra})


@pytest.mark.asyncio
async def test_create_and_list(client):
    resp = await _make(client, "  Reaction   images ", description="  for chat ")
    assert resp.status_code == 201
    made = await resp.get_json()
    assert (made["name"], made["slug"], made["description"]) == (
        "Reaction images", "reaction-images", "for chat",
    )
    assert made["count"] == 0 and made["cover"] is None
    rows = await (await client.get("/api/collections")).get_json()
    assert [r["name"] for r in rows] == ["Reaction images"]


@pytest.mark.asyncio
async def test_names_are_unique_regardless_of_case(client):
    assert (await _make(client, "Memes")).status_code == 201
    assert (await _make(client, "memes")).status_code == 409


@pytest.mark.asyncio
async def test_same_slug_names_get_distinct_folders(client):
    a = await (await _make(client, "Memes!")).get_json()
    b = await (await _make(client, "Memes?")).get_json()
    assert (a["slug"], b["slug"]) == ("memes", "memes-2")


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 81}, {"name": 3}])
async def test_a_name_is_required(client, body):
    assert (await client.post("/api/collections", json=body)).status_code == 400


@pytest.mark.asyncio
async def test_add_and_remove_pictures_with_count_and_cover(client, db):
    one, two = await _img(db, 1), await _img(db, 2)
    await db.commit()
    made = await (await _make(client, "Refs")).get_json()
    url = f"/api/collections/{made['id']}/images"

    resp = await client.post(url, json={"image_ids": [one.id, two.id, 999_999]})
    assert resp.status_code == 200
    body = await resp.get_json()
    assert (body["added"], body["unknown"], body["collection"]["count"]) == (2, 1, 2)
    assert body["collection"]["cover"]["id"] in (one.id, two.id)

    # Adding one that is already in changes nothing.
    again = await (await client.post(url, json={"image_ids": [one.id]})).get_json()
    assert (again["added"], again["collection"]["count"]) == (0, 2)

    gone = await (await client.post(f"{url}/remove", json={"image_ids": [one.id]})).get_json()
    assert (gone["removed"], gone["collection"]["count"]) == (1, 1)
    assert gone["collection"]["cover"]["id"] == two.id


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    {}, {"image_ids": []}, {"image_ids": ["1"]}, {"image_ids": [True]},
])
async def test_image_ids_must_be_a_list_of_ids(client, body):
    made = await (await _make(client, "Refs")).get_json()
    resp = await client.post(f"/api/collections/{made['id']}/images", json=body)
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_rename_keeps_the_folder_and_delete_keeps_the_pictures(client, db):
    pic = await _img(db, 1)
    await db.commit()
    made = await (await _make(client, "Walls")).get_json()
    await client.post(f"/api/collections/{made['id']}/images", json={"image_ids": [pic.id]})

    renamed = await client.patch(
        f"/api/collections/{made['id']}", json={"name": "Wallpapers", "description": ""},
    )
    assert renamed.status_code == 200
    body = await renamed.get_json()
    assert (body["name"], body["slug"], body["description"]) == ("Wallpapers", "walls", None)

    assert (await client.delete(f"/api/collections/{made['id']}")).status_code == 204
    assert (await client.get(f"/api/collections/{made['id']}")).status_code == 404
    still = (await db.execute(select(ImageRecord.id).where(ImageRecord.id == pic.id))).first()
    assert still is not None


@pytest.mark.asyncio
async def test_unknown_collection_is_404(client):
    assert (await client.patch("/api/collections/424242", json={"name": "x"})).status_code == 404
    resp = await client.post("/api/collections/424242/images", json={"image_ids": [1]})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_the_collections_a_picture_is_in(client, db):
    pic = await _img(db, 7)
    await db.commit()
    memes = await (await _make(client, "Memes")).get_json()
    refs = await (await _make(client, "Refs")).get_json()
    await _make(client, "Empty")
    for c in (memes, refs):
        await client.post(f"/api/collections/{c['id']}/images", json={"image_ids": [pic.id]})
    body = await (await client.get(f"/api/collections/of-image/{pic.id}")).get_json()
    assert body == {"collection_ids": sorted([memes["id"], refs["id"]])}


async def _id(c) -> int:
    return (await (await c.get("/api/auth/me")).get_json())["account"]["id"]


async def _names(c) -> list[str]:
    return [r["name"] for r in await (await c.get("/api/collections")).get_json()]


@pytest.mark.asyncio
async def test_each_account_sees_only_its_own_until_it_shares(client, client_as):
    """A collection is its owner's: anyone else gets 404 for it, the same as
    for one that doesn't exist."""
    mine = await (await _make(client, "Mine")).get_json()
    assert mine["access"] == "owner" and mine["owner"]["id"] == await _id(client)
    async with client_as("viewer") as viewer:
        theirs = await viewer.post("/api/collections", json={"name": "Mine"})
        assert theirs.status_code == 201, "a viewer keeps collections, and names are per owner"
        assert await _names(viewer) == ["Mine"]
        assert (await (await viewer.get("/api/collections")).get_json())[0]["id"] != mine["id"]
        for resp in (
            await viewer.get(f"/api/collections/{mine['id']}"),
            await viewer.patch(f"/api/collections/{mine['id']}", json={"name": "x"}),
            await viewer.delete(f"/api/collections/{mine['id']}"),
            await viewer.post(f"/api/collections/{mine['id']}/images", json={"image_ids": [1]}),
            await viewer.get(f"/api/collections/{mine['id']}/sharing"),
            await viewer.get(f"/api/gallery/scroll?collection_id={mine['id']}"),
        ):
            assert resp.status_code == 404
    assert await _names(client) == ["Mine"]


@pytest.mark.asyncio
async def test_sharing_to_view_to_change_and_from_a_date(client, client_as, db):
    pic = await _img(db, 1)
    # The picture's artist is released to everyone, so the viewer can see it
    # and, with change access, add it: a viewer adds only what it can see.
    artist = await (await client.post("/api/artists", json={"name": "Refs artist"})).get_json()
    pic.artist_id = artist["id"]
    await db.commit()
    everyone = {"releases": [{"everyone": True}]}
    await client.put(f"/api/artists/{artist['id']}/releases", json=everyone)
    refs = await (await _make(client, "Refs")).get_json()
    share = f"/api/collections/{refs['id']}/sharing"
    async with client_as("viewer") as viewer:
        vid = await _id(viewer)

        # Shared to view: it is listed, and can't be changed, deleted or reshared.
        put = await client.put(share, json={"releases": [{"user_id": vid}]})
        assert put.status_code == 200
        assert (await put.get_json())["releases"][0]["user_id"] == vid
        row = (await (await viewer.get("/api/collections")).get_json())[0]
        assert (row["id"], row["access"]) == (refs["id"], "view")
        assert "shared" not in row, "only the owner reads who else it is shared with"
        add = await viewer.post(f"{share[:-8]}/images", json={"image_ids": [pic.id]})
        assert add.status_code == 403
        assert (await viewer.patch(share[:-8], json={"name": "x"})).status_code == 403
        assert (await viewer.put(share, json={"releases": []})).status_code == 403
        scroll = await viewer.get(f"/api/gallery/scroll?collection_id={refs['id']}")
        assert scroll.status_code == 200

        # Shared to change: pictures and the name, but not deleting or resharing.
        await client.put(share, json={"editors": [{"user_id": vid}]})
        assert (await (await viewer.get(share[:-8])).get_json())["access"] == "edit"
        add = await viewer.post(f"{share[:-8]}/images", json={"image_ids": [pic.id]})
        assert (await add.get_json())["added"] == 1
        assert (await viewer.patch(share[:-8], json={"name": "Refs 2"})).status_code == 200
        assert (await viewer.delete(share[:-8])).status_code == 403
        assert (await viewer.get(share)).status_code == 403

        # A release whose date hasn't come opens nothing yet.
        later = {"user_id": vid, "available_from": "2999-01-01T00:00:00+00:00"}
        assert (await client.put(share, json={"releases": [later]})).status_code == 200
        assert (await viewer.get(share[:-8])).status_code == 404
        owner_row = await (await client.get(share[:-8])).get_json()
        assert owner_row["shared"]["releases"][0]["available_from"].startswith("2999-01-01")

        # A group, and everyone signed in.
        group = (await (await client.post(
            "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]
        await client.put(f"/api/people/groups/{group['id']}/members", json={"user_ids": [vid]})
        await client.put(share, json={"releases": [{"group_id": group["id"]}]})
        assert (await viewer.get(share[:-8])).status_code == 200
        async with client_as("viewer") as other:
            assert (await other.get(share[:-8])).status_code == 404
            await client.put(share, json={"releases": [{"everyone": True}]})
            assert (await other.get(share[:-8])).status_code == 200


@pytest.mark.asyncio
async def test_a_viewer_shares_with_chosen_accounts_only(client, client_as):
    admin = (await (await client.get("/api/auth/me")).get_json())["account"]
    group = (await (await client.post(
        "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]
    async with client_as("viewer") as viewer:
        made = await (await viewer.post("/api/collections", json={"name": "Faves"})).get_json()
        share = f"/api/collections/{made['id']}/sharing"
        assert (await viewer.put(share, json={"releases": [{"everyone": True}]})).status_code == 403
        assert (await viewer.put(
            share, json={"releases": [{"group_id": group["id"]}]})).status_code == 403
        assert (await viewer.put(
            share, json={"editors": [{"group_id": group["id"]}]})).status_code == 403
        assert (await viewer.put(
            share, json={"releases": [{"username": "nobody-here"}]})).status_code == 400
        assert (await viewer.put(share, json={"editors": [{"everyone": True}]})).status_code == 400
        ok = await viewer.put(share, json={"releases": [{"username": admin["username"].upper()}]})
        assert ok.status_code == 200
    row = await (await client.get(f"/api/collections/{made['id']}")).get_json()
    assert row["access"] == "view"
