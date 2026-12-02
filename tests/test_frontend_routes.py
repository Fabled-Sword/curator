"""The SPA catch-all serves pages, never a missing API endpoint."""
import pytest

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/does-not-exist", "/api/tags/None/stats", "/api"])
async def test_an_unknown_api_path_is_a_json_404(client, path):
    r = await client.get(path)
    assert r.status_code == 404
    assert await r.get_json() == {"error": "not_found"}


@pytest.mark.asyncio
async def test_a_page_path_still_gets_the_app(client):
    """History-mode routes like /gallery are the SPA's to render. In CI there
    is no built frontend, so the fallback's own answer is what is checked:
    it is not the API's 404."""
    r = await client.get("/gallery")
    assert not (r.status_code == 404 and r.content_type == "application/json")
