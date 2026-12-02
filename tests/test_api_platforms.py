import pytest

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_platforms_returns_the_supported_four(client):
    resp = await client.get("/api/platforms")
    assert resp.status_code == 200
    body = await resp.get_json()
    platforms = body["platforms"]
    assert set(platforms.keys()) == {
        "patreon", "subscribestar", "hentaifoundry", "discord",
    }
    assert "fanbox" not in platforms
    assert "deviantart" not in platforms  # retired
    assert "pixiv" not in platforms  # retired


@pytest.mark.asyncio
async def test_platforms_record_shape(client):
    """Each platform is its key and display name: the Artists filter's items."""
    body = await (await client.get("/api/platforms")).get_json()
    assert body["platforms"]["patreon"] == {"key": "patreon", "name": "Patreon"}
