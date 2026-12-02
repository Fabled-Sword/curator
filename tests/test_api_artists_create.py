import pytest

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_create_artist_returns_201(client):
    resp = await client.post("/api/artists", json={"name": "Alice"})
    assert resp.status_code == 201
    body = await resp.get_json()
    assert body["name"] == "Alice"
    assert body["slug"] == "alice"
    assert body["created"] is True


@pytest.mark.asyncio
async def test_create_artist_idempotent(client):
    a = await client.post("/api/artists", json={"name": "Bob"})
    b = await client.post("/api/artists", json={"name": "Bob"})
    assert (await a.get_json())["created"] is True
    body_b = await b.get_json()
    assert body_b["created"] is False
    assert body_b["id"] == (await a.get_json())["id"]


@pytest.mark.asyncio
async def test_create_artist_rejects_empty(client):
    resp = await client.post("/api/artists", json={"name": "   "})
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_autocomplete_returns_matches(client):
    await client.post("/api/artists", json={"name": "Alice"})
    await client.post("/api/artists", json={"name": "Alice Cooper"})
    await client.post("/api/artists", json={"name": "Bob"})
    resp = await client.get("/api/artists/autocomplete?q=alic")
    assert resp.status_code == 200
    names = [a["name"] for a in await resp.get_json()]
    assert "Alice" in names
    assert "Alice Cooper" in names
    assert "Bob" not in names


@pytest.mark.asyncio
async def test_autocomplete_empty_query(client):
    resp = await client.get("/api/artists/autocomplete?q=")
    assert resp.status_code == 200
    assert await resp.get_json() == []


@pytest.mark.asyncio
async def test_patch_renames_display_name_only(client):
    # PATCH renames the display name; slug unchanged (paths safe).
    created = await (await client.post("/api/artists", json={"name": "12345678"})).get_json()
    resp = await client.patch(
        f"/api/artists/{created['id']}", json={"name": "Kanade Sora"}
    )
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body["name"] == "Kanade Sora"
    assert body["slug"] == created["slug"]        # slug frozen


@pytest.mark.asyncio
async def test_patch_rename_validation(client):
    created = await (await client.post("/api/artists", json={"name": "Nn"})).get_json()
    assert (await client.patch(
        f"/api/artists/{created['id']}", json={"name": "  "}
    )).status_code == 400
    assert (await client.patch(
        f"/api/artists/{created['id']}", json={})).status_code == 400
    assert (await client.patch(
        "/api/artists/999999", json={"name": "Ghost"})).status_code == 404


@pytest.mark.asyncio
async def test_names_lists_every_artist_alphabetically(client):
    """The Latest feed's artist filter shows this list before anything is typed.
    `autocomplete` stays empty for an empty query; this is the full list."""
    for name in ("zed", "Alice", "bob"):
        await client.post("/api/artists", json={"name": name})
    resp = await client.get("/api/artists/names")
    assert resp.status_code == 200
    body = await resp.get_json()
    assert [a["name"] for a in body] == ["Alice", "bob", "zed"]
    assert set(body[0]) == {"id", "name", "slug"}
