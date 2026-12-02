"""Sign-in required: what a visitor who isn't signed in can reach, what
the GPU agent's token opens, and the first account."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app import gate
from backend.app.models import AppSetting, AuthSettings, SavedSearch

pytestmark = pytest.mark.integration

PASSWORD = "first-admin-password"


@pytest.fixture
def first_account_redis(monkeypatch, _redis_markers):
    monkeypatch.setattr("backend.app.api.auth.app_redis", lambda: _redis_markers)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/platforms", "/thumbs/a/b.webp", "/content/a/b.png"])
async def test_a_visitor_who_isnt_signed_in_is_refused(anon_client, path):
    resp = await anon_client.get(path)
    assert resp.status_code == 401
    assert (await resp.get_json()) == {"error": "sign_in_required"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/health", "/api/auth/me"])
async def test_health_and_who_am_i_stay_open(anon_client, path):
    assert (await anon_client.get(path)).status_code == 200


@pytest.mark.asyncio
async def test_a_signed_in_account_passes(client):
    assert (await client.get("/api/platforms")).status_code == 200


@pytest.mark.asyncio
async def test_the_agent_token_opens_the_agents_paths_and_nothing_else(anon_client, db):
    db.add(AppSetting(key="gpu_agent_token", value="agent-secret"))
    await db.commit()
    bearer = {"Authorization": "Bearer agent-secret"}

    assert (await anon_client.get("/api/gpu/status", headers=bearer)).status_code == 200
    # Past the gate: the file isn't there, so the library route answers 404.
    assert (await anon_client.get("/content/a/b.png", headers=bearer)).status_code == 404
    assert (await anon_client.get("/api/platforms", headers=bearer)).status_code == 401
    assert (await anon_client.get("/api/gpu/token", headers=bearer)).status_code == 401
    wrong = {"Authorization": "Bearer guessed"}
    assert (await anon_client.get("/api/gpu/status", headers=wrong)).status_code == 401


@pytest.mark.asyncio
async def test_the_first_account_is_admin_and_registration_then_closes(
    anon_client, first_account_redis,
):
    setup = (await (await anon_client.get("/api/auth/me")).get_json())["setup"]
    assert setup["needed"] is True
    assert setup["open"] is True

    resp = await anon_client.post(
        "/api/auth/register", json={"username": "Owner", "password": PASSWORD})
    assert resp.status_code == 200
    assert (await resp.get_json())["account"]["role"] == "admin"
    # Registering signed the browser in.
    assert (await anon_client.get("/api/platforms")).status_code == 200

    again = await anon_client.post(
        "/api/auth/register", json={"username": "Second", "password": PASSWORD})
    assert again.status_code == 403
    assert (await again.get_json())["error"] == "registration_closed"
    after = (await (await anon_client.get("/api/auth/me")).get_json())["setup"]
    assert after["needed"] is False


@pytest.mark.asyncio
async def test_the_first_account_takes_what_was_saved_before_accounts(
    anon_client, db, first_account_redis,
):
    """A search saved before sign-in existed has no owner; the first account
    made takes it, so upgrading keeps it."""
    db.add(SavedSearch(name="Before accounts", query={"media": "image"}))
    await db.commit()
    resp = await anon_client.post(
        "/api/auth/register", json={"username": "Owner", "password": PASSWORD})
    assert resp.status_code == 200
    rows = await (await anon_client.get("/api/saved-searches")).get_json()
    assert [r["name"] for r in rows] == ["Before accounts"]


@pytest.mark.asyncio
async def test_the_first_account_cant_be_made_once_the_window_has_passed(
    app, anon_client, first_account_redis,
):
    app.config["CURATOR_STARTED_AT"] = datetime.now(UTC) - timedelta(hours=1)

    setup = (await (await anon_client.get("/api/auth/me")).get_json())["setup"]
    assert setup["needed"] is True
    assert setup["open"] is False
    resp = await anon_client.post(
        "/api/auth/register", json={"username": "Late", "password": PASSWORD})
    assert resp.status_code == 403
    assert (await resp.get_json())["error"] == "setup_window_closed"


@pytest.mark.asyncio
async def test_a_short_password_is_refused_and_makes_no_account(anon_client, first_account_redis):
    resp = await anon_client.post(
        "/api/auth/register", json={"username": "Owner", "password": "short"})
    assert resp.status_code == 400
    setup = (await (await anon_client.get("/api/auth/me")).get_json())["setup"]
    assert setup["needed"] is True


@pytest.mark.integration
@pytest.mark.asyncio
async def test_hsts_follows_the_trusted_proxy(anon_client, db):
    """Strict-Transport-Security only when the trusted proxy reports HTTPS
    (one hop by default); never on plain HTTP, and never at zero hops."""
    https = {"X-Forwarded-Proto": "https"}
    plain = await anon_client.get("/api/health")
    assert "Strict-Transport-Security" not in plain.headers
    proxied = await anon_client.get("/api/health", headers=https)
    assert proxied.headers["Strict-Transport-Security"] == "max-age=31536000"

    settings = await AuthSettings.load(db)
    settings.trusted_proxy_hops = 0
    await db.commit()
    gate.clear_caches()
    try:
        untrusted = await anon_client.get("/api/health", headers=https)
        assert "Strict-Transport-Security" not in untrusted.headers
    finally:
        settings.trusted_proxy_hops = 1
        await db.commit()
