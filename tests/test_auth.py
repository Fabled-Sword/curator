"""Accounts and sign-in: password hashes, the trusted-proxy reading, and
the sign-in, who-am-I and sign-out routes."""

import pytest

from backend.app.services import auth
from backend.app.services.proxy import trusted_entry

# --- the forwarding headers (no database) -------------------------------------


@pytest.mark.parametrize(("header", "hops", "expected"), [
    ("203.0.113.9", 1, "203.0.113.9"),
    ("198.51.100.7, 203.0.113.9", 1, "203.0.113.9"),  # a client-forged entry is ignored
    ("198.51.100.7, 203.0.113.9", 2, "198.51.100.7"),
    ("203.0.113.9", 2, "203.0.113.9"),  # a short header reads where the first proxy wrote
    ("203.0.113.9", 0, None),  # no trusted proxy, no header believed
    ("", 1, None),
    (" , ", 1, None),
])
def test_only_the_trusted_proxys_entry_is_believed(header, hops, expected):
    assert trusted_entry(header, hops) == expected


# --- password hashes (no database) --------------------------------------------


def test_a_password_checks_against_its_own_hash_only():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("scrypt$")
    assert auth.verify_password("correct horse", stored)
    assert not auth.verify_password("correct hors", stored)
    assert auth.hash_password("correct horse") != stored  # a fresh salt each time


@pytest.mark.parametrize("stored", ["", "plain", "bcrypt$1$2$3$aa$bb", "scrypt$x$8$1$aa$bb"])
def test_a_malformed_hash_never_opens(stored):
    assert not auth.verify_password("anything", stored)


def test_short_passwords_and_empty_usernames_are_refused():
    with pytest.raises(auth.AccountError):
        auth.check_password_rules("short")
    with pytest.raises(auth.AccountError):
        auth.clean_username("   ")


# --- the routes (database) ----------------------------------------------------


@pytest.fixture
def signin_redis(monkeypatch, _redis_markers):
    monkeypatch.setattr("backend.app.api.auth.app_redis", lambda: _redis_markers)
    return _redis_markers


async def _account(db, name="mira", password="a-long-password", role="editor"):
    account = await auth.create_account(db, username=name, password=password, role=role)
    await db.commit()
    return account


def _session_cookie(resp) -> str:
    for line in resp.headers.getlist("Set-Cookie"):
        if line.startswith("curator_session="):
            return line
    raise AssertionError("no session cookie was set")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_signing_in_out_and_asking_who_is_signed_in(anon_client, db, signin_redis):
    await _account(db, name="Mira")

    assert (await (await anon_client.get("/api/auth/me")).get_json())["account"] is None

    resp = await anon_client.post(
        "/api/auth/login", json={"username": "mira", "password": "a-long-password"})
    assert resp.status_code == 200
    cookie = _session_cookie(resp)
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Secure" not in cookie  # plain HTTP: a Secure cookie would never come back
    token = cookie.split(";")[0].split("=", 1)[1]

    me = await (await anon_client.get(
        "/api/auth/me", headers={"Cookie": f"curator_session={token}"})).get_json()
    assert me["account"]["username"] == "Mira"
    assert me["account"]["role"] == "editor"

    await anon_client.post("/api/auth/logout", headers={"Cookie": f"curator_session={token}"})
    after = await (await anon_client.get(
        "/api/auth/me", headers={"Cookie": f"curator_session={token}"})).get_json()
    assert after["account"] is None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_cookie_is_secure_when_the_trusted_proxy_says_https(
    anon_client, db, signin_redis,
):
    await _account(db)
    resp = await anon_client.post(
        "/api/auth/login", json={"username": "mira", "password": "a-long-password"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert "Secure" in _session_cookie(resp)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_wrong_password_or_a_disabled_account_opens_nothing(anon_client, db, signin_redis):
    account = await _account(db)
    wrong = await anon_client.post(
        "/api/auth/login", json={"username": "mira", "password": "nope-nope"})
    assert wrong.status_code == 401
    unknown = await anon_client.post(
        "/api/auth/login", json={"username": "nobody", "password": "a-long-password"})
    assert unknown.status_code == 401

    account.disabled = True
    await db.commit()
    disabled = await anon_client.post(
        "/api/auth/login", json={"username": "mira", "password": "a-long-password"})
    assert disabled.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
async def test_repeated_failures_from_one_address_are_refused(anon_client, db, signin_redis):
    await _account(db)
    for _ in range(10):
        r = await anon_client.post(
            "/api/auth/login", json={"username": "mira", "password": "wrong-wrong"})
        assert r.status_code == 401
    # Even the right password is refused until the window ends.
    blocked = await anon_client.post(
        "/api/auth/login", json={"username": "mira", "password": "a-long-password"})
    assert blocked.status_code == 429


@pytest.mark.integration
@pytest.mark.asyncio
async def test_usernames_are_one_account_whatever_the_case(db):
    await _account(db, name="Mira")
    with pytest.raises(auth.AccountError):
        await auth.create_account(db, username="MIRA", password="another-password", role="viewer")
