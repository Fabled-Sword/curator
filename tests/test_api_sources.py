import pytest

from backend.app.models import Artist, Source

pytestmark = pytest.mark.integration


@pytest.fixture
async def two_artists(db):
    a = Artist(name="Alice", slug="alice")
    b = Artist(name="Bob", slug="bob")
    db.add_all([a, b])
    await db.flush()
    src = Source(artist_id=a.id, platform="patreon", url="https://www.patreon.com/alice")
    db.add(src)
    await db.commit()
    return a, b, src


@pytest.mark.asyncio
async def test_reassign_moves_the_source(client, two_artists):
    _a, b, src = two_artists
    resp = await client.post(
        f"/api/sources/{src.id}/reassign", json={"target_artist_id": b.id},
    )
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body == {"id": src.id, "artist_id": b.id, "platform": "patreon"}


@pytest.mark.asyncio
async def test_reassign_needs_an_integer_target(client, two_artists):
    _a, _b, src = two_artists
    resp = await client.post(
        f"/api/sources/{src.id}/reassign", json={"target_artist_id": "bob"},
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_reassign_unknown_target_is_404(client, two_artists):
    _a, _b, src = two_artists
    resp = await client.post(
        f"/api/sources/{src.id}/reassign", json={"target_artist_id": 999999},
    )
    assert resp.status_code == 404
    assert (await resp.get_json())["error"] == "artist_not_found"


@pytest.mark.asyncio
async def test_reassign_unknown_source_is_404(client, two_artists):
    _a, b, _src = two_artists
    resp = await client.post(
        "/api/sources/999999/reassign", json={"target_artist_id": b.id},
    )
    assert resp.status_code == 404
