"""The admin's People page: accounts, invites, password resets, and the
last admin who can't be removed."""

import pytest

from backend.app.services import auth

integration = pytest.mark.integration

PASSWORD = "a-long-password"


async def _account(db, name: str, role: str = "editor") -> int:
    account = await auth.create_account(db, username=name, password=PASSWORD, role=role)
    await db.commit()
    return account.id


async def _me(c) -> dict:
    return (await (await c.get("/api/auth/me")).get_json())["account"]


async def _sign_in(c, name: str, password: str = PASSWORD):
    return await c.post("/api/auth/login", json={"username": name, "password": password})


@integration
@pytest.mark.asyncio
async def test_only_an_admin_sees_the_people(client, client_as, db):
    await _account(db, "mira")
    body = await (await client.get("/api/people")).get_json()
    names = [a["username"] for a in body["accounts"]]
    assert "mira" in names and (await _me(client))["username"] in names
    assert body["invite_days"] == [1, 7, 30]

    async with client_as("editor") as c:
        assert (await c.get("/api/people")).status_code == 403


@integration
@pytest.mark.asyncio
async def test_an_invite_makes_one_account_with_its_role(client, anon_client, app):
    made = await client.post("/api/people/invites", json={"role": "viewer", "days": 7})
    assert made.status_code == 201
    token = (await made.get_json())["token"]
    assert len((await (await client.get("/api/people")).get_json())["invites"]) == 1

    info = await anon_client.get(f"/api/auth/invite?token={token}")
    assert (await info.get_json())["role"] == "viewer"

    joined = await anon_client.post(
        "/api/auth/register", json={"username": "wren", "password": PASSWORD, "invite": token},
    )
    assert joined.status_code == 200
    assert (await joined.get_json())["account"]["role"] == "viewer"
    assert (await _me(anon_client))["username"] == "wren"

    async with app.test_client() as other:
        again = await other.post(
            "/api/auth/register",
            json={"username": "wren2", "password": PASSWORD, "invite": token},
        )
        assert again.status_code == 400
        assert (await other.get(f"/api/auth/invite?token={token}")).status_code == 404
    assert (await (await client.get("/api/people")).get_json())["invites"] == []


@integration
@pytest.mark.asyncio
async def test_a_withdrawn_or_made_up_invite_opens_nothing(client, anon_client):
    made = await (await client.post(
        "/api/people/invites", json={"role": "editor", "days": 1})).get_json()
    assert (await client.delete(f"/api/people/invites/{made['invite']['id']}")).status_code == 204
    assert (await anon_client.get(f"/api/auth/invite?token={made['token']}")).status_code == 404
    joined = await anon_client.post(
        "/api/auth/register", json={"username": "x", "password": PASSWORD, "invite": "made-up"},
    )
    assert joined.status_code == 400
    bad = await client.post("/api/people/invites", json={"role": "editor", "days": 3})
    assert bad.status_code == 400


@integration
@pytest.mark.asyncio
async def test_the_last_admin_stays_an_admin(client, db):
    me = await _me(client)
    demote = await client.patch(f"/api/people/{me['id']}", json={"role": "editor"})
    assert demote.status_code == 400
    assert "only admin" in (await demote.get_json())["detail"]
    off = await client.patch(f"/api/people/{me['id']}", json={"disabled": True})
    assert off.status_code == 400

    await _account(db, "ada", role="admin")
    demote = await client.patch(f"/api/people/{me['id']}", json={"role": "editor"})
    assert demote.status_code == 200
    assert (await demote.get_json())["account"]["role"] == "editor"


@integration
@pytest.mark.asyncio
async def test_disabling_an_account_signs_it_out(client, anon_client, db):
    mira = await _account(db, "mira")
    assert (await _sign_in(anon_client, "mira")).status_code == 200
    assert (await _me(anon_client))["username"] == "mira"

    resp = await client.patch(f"/api/people/{mira}", json={"disabled": True, "can_tag": False})
    assert resp.status_code == 200
    assert (await _me(anon_client)) is None
    assert (await _sign_in(anon_client, "mira")).status_code == 401


@integration
@pytest.mark.asyncio
async def test_an_admin_resets_a_password(client, anon_client, db):
    mira = await _account(db, "mira")
    short = await client.post(f"/api/people/{mira}/password", json={"password": "short"})
    assert short.status_code == 400
    resp = await client.post(f"/api/people/{mira}/password", json={"password": "a-new-password"})
    assert resp.status_code == 200
    assert (await _sign_in(anon_client, "mira")).status_code == 401
    assert (await _sign_in(anon_client, "mira", "a-new-password")).status_code == 200


@integration
@pytest.mark.asyncio
async def test_changing_your_own_password_keeps_you_signed_in(anon_client, app, db, client):
    await _account(db, "mira")
    async with app.test_client() as elsewhere:
        await _sign_in(elsewhere, "mira")
        await _sign_in(anon_client, "mira")

        wrong = await anon_client.post(
            "/api/auth/password", json={"current": "nope-nope", "password": "a-new-password"},
        )
        assert wrong.status_code == 400
        resp = await anon_client.post(
            "/api/auth/password", json={"current": PASSWORD, "password": "a-new-password"},
        )
        assert resp.status_code == 200
        assert (await _me(anon_client))["username"] == "mira"
        assert (await _me(elsewhere)) is None


@integration
@pytest.mark.asyncio
async def test_the_guided_setup_waits_for_an_admin_until_it_is_done(client, client_as):
    async def pending(c):
        return (await (await c.get("/api/auth/me")).get_json())["setup"].get("guide_pending")

    assert await pending(client) is True
    async with client_as("editor") as c:
        assert await pending(c) is None
        assert (await c.post("/api/auth/setup-guide/done")).status_code == 403

    assert (await client.post("/api/auth/setup-guide/done")).status_code == 200
    assert await pending(client) is False


@integration
@pytest.mark.asyncio
async def test_the_recovery_command_lets_a_locked_out_account_back_in(
    client, anon_client, db, monkeypatch,
):
    from backend.app.scripts import account as recovery

    mira = await _account(db, "mira")
    await client.patch(f"/api/people/{mira}", json={"disabled": True})
    monkeypatch.setenv("FC_NEW_PASSWORD", "a-recovered-password")
    assert recovery.main(["reset-password", "MIRA", "--admin"]) == 0

    resp = await _sign_in(anon_client, "mira", "a-recovered-password")
    assert resp.status_code == 200
    assert (await resp.get_json())["account"]["role"] == "admin"


@integration
@pytest.mark.asyncio
async def test_the_trusted_proxy_count_decides_which_address_is_believed(client, client_as):
    """Settings › People sets how many proxies are trusted; the answer shows
    what this request came through and the address that count believes."""
    chain = {"X-Forwarded-For": "198.51.100.7, 192.0.2.2"}
    async with client_as("editor") as c:
        assert (await c.get("/api/people/sign-in")).status_code == 403
        assert (await c.patch(
            "/api/people/sign-in", json={"trusted_proxy_hops": 0})).status_code == 403

    seen = await (await client.get("/api/people/sign-in", headers=chain)).get_json()
    assert seen["trusted_proxy_hops"] == 1
    assert seen["this_request"]["proxies"] == 2
    assert seen["this_request"]["address"] == "192.0.2.2"

    try:
        two = await client.patch(
            "/api/people/sign-in", json={"trusted_proxy_hops": 2}, headers=chain)
        assert (await two.get_json())["this_request"]["address"] == "198.51.100.7"
        again = await (await client.get("/api/people/sign-in")).get_json()
        assert again["trusted_proxy_hops"] == 2

        for bad in (-1, 6, "2", True, None):
            resp = await client.patch("/api/people/sign-in", json={"trusted_proxy_hops": bad})
            assert resp.status_code == 400, bad
    finally:
        await client.patch("/api/people/sign-in", json={"trusted_proxy_hops": 1})


@integration
@pytest.mark.asyncio
async def test_groups_hold_accounts_and_an_invite_joins_its_groups(
    client, client_as, anon_client, db,
):
    """An admin names groups and puts accounts in them; an invite that names
    groups puts the account it makes in them."""
    async with client_as("editor") as c:
        assert (await c.post("/api/people/groups", json={"name": "Nope"})).status_code == 403

    made = await client.post("/api/people/groups", json={"name": "  Early   access "})
    assert made.status_code == 201
    early = (await made.get_json())["group"]
    assert early["name"] == "Early access" and early["member_ids"] == []
    for bad in ("early ACCESS", "   ", None, 7):
        resp = await client.post("/api/people/groups", json={"name": bad})
        assert resp.status_code == 400, bad
    later = (await (await client.post(
        "/api/people/groups", json={"name": "Later"})).get_json())["group"]
    taken = await client.patch(f"/api/people/groups/{later['id']}", json={"name": "Early Access"})
    assert taken.status_code == 400

    mira = await _account(db, "mira", "viewer")
    put = await client.put(f"/api/people/groups/{early['id']}/members", json={"user_ids": [mira]})
    assert (await put.get_json())["group"]["member_ids"] == [mira]
    for bad in ("x", [True], [mira, 999999]):
        resp = await client.put(
            f"/api/people/groups/{early['id']}/members", json={"user_ids": bad})
        assert resp.status_code == 400, bad
    renamed = await client.patch(f"/api/people/groups/{early['id']}", json={"name": "Patrons"})
    assert (await renamed.get_json())["group"] == {
        "id": early["id"], "name": "Patrons", "member_ids": [mira],
    }

    assert (await client.post("/api/people/invites", json={
        "role": "viewer", "days": 7, "group_ids": [999999],
    })).status_code == 400
    invite = await (await client.post("/api/people/invites", json={
        "role": "viewer", "days": 7, "group_ids": [early["id"], later["id"]],
    })).get_json()
    assert invite["invite"]["group_ids"] == sorted([early["id"], later["id"]])
    listed = await (await client.get("/api/people")).get_json()
    assert listed["invites"][0]["group_ids"] == sorted([early["id"], later["id"]])
    assert [g["name"] for g in listed["groups"]] == ["Later", "Patrons"]

    # A group deleted after the invite was made is simply not joined.
    assert (await client.delete(f"/api/people/groups/{later['id']}")).status_code == 204
    joined = await anon_client.post("/api/auth/register", json={
        "username": "wren", "password": PASSWORD, "invite": invite["token"],
    })
    wren = (await joined.get_json())["account"]["id"]
    groups = (await (await client.get("/api/people")).get_json())["groups"]
    assert groups == [{"id": early["id"], "name": "Patrons", "member_ids": sorted([mira, wren])}]

    # Deleting a group leaves its members' accounts.
    assert (await client.delete(f"/api/people/groups/{early['id']}")).status_code == 204
    after = await (await client.get("/api/people")).get_json()
    assert after["groups"] == []
    assert {"mira", "wren"} <= {a["username"] for a in after["accounts"]}
