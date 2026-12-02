"""Share links (api/share_links.py, api/shared.py): anyone holding a link
sees its one collection or post, read-only and without an account. It shows
none of the item's pictures kept from viewers, nothing outside the item, and
nothing before the item opens; it stops working when revoked or expired."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from backend.app import frontend
from backend.app.capabilities import OPEN, ROUTES
from backend.app.models import ImageRecord, ShareLink
from backend.app.services import gallery_service

pytestmark = pytest.mark.integration

FUTURE = "2999-01-01T00:00:00+00:00"
# Every hidden picture's name carries it, so an answer that hands one out does.
_MARK = b"secret"


@pytest.fixture
def library(tmp_path, monkeypatch):
    content, thumbs = tmp_path / "content", tmp_path / "thumbs"
    content.mkdir()
    thumbs.mkdir()
    for module in (frontend, gallery_service):
        monkeypatch.setattr(module, "CONTENT_ROOT", content)
        monkeypatch.setattr(module, "THUMBS_DIR", thumbs)
    return content, thumbs


async def _img(db, library, name: str, **kw) -> ImageRecord:
    """A picture whose file, thumbnail, path and sha256 all carry `name`."""
    content, thumbs = library
    sha = (name * 64)[:64]
    path = content / name / f"{name}.jpg"
    path.parent.mkdir()
    path.write_bytes(name.encode())
    thumb = thumbs / sha[:3] / f"{sha}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    thumb.write_bytes(name.encode())
    rec = ImageRecord(
        path=str(path), sha256=sha, size_bytes=len(name), mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown", **kw,
    )
    db.add(rec)
    await db.flush()
    return rec


async def _collection(client, name: str, image_ids: list[int]) -> int:
    made = await (await client.post("/api/collections", json={"name": name})).get_json()
    added = await client.post(f"/api/collections/{made['id']}/images", json={
        "image_ids": image_ids,
    })
    assert added.status_code == 200, await added.get_json()
    return made["id"]


async def _link(client, **item) -> tuple[int, str]:
    resp = await client.post("/api/share-links", json=item)
    assert resp.status_code == 201, await resp.get_json()
    body = await resp.get_json()
    return body["link"]["id"], body["token"]


async def _status(c, url: str) -> int:
    return (await c.get(url)).status_code


@pytest.mark.asyncio
async def test_a_link_shows_its_collection_and_nothing_else(client, anon_client, db, library):
    shown = await _img(db, library, "shown")
    kept = await _img(db, library, "secretkept", kept_from_viewers=True)
    outside = await _img(db, library, "secretoutside")
    await db.commit()
    cid = await _collection(client, "Sketches", [shown.id, kept.id])
    link_id, token = await _link(client, collection_id=cid, label="  For the   forum ")

    resp = await anon_client.get(f"/s/{token}/item")
    assert resp.status_code == 200
    assert resp.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert _MARK not in await resp.get_data()
    body = await resp.get_json()
    assert (body["kind"], body["title"], body["opens_at"]) == ("collection", "Sketches", None)
    assert [i["id"] for i in body["images"]] == [shown.id], "a kept picture isn't shown"
    assert body["image_count"] == 1 and body["next_offset"] is None
    assert await _status(anon_client, body["images"][0]["thumbnail_url"]) == 200
    assert await (await anon_client.get(body["images"][0]["image_url"])).get_data() == b"shown"

    for hidden in (kept, outside):
        assert await _status(anon_client, f"/s/{token}/content/{hidden.id}") == 404
        assert await _status(anon_client, f"/s/{token}/thumbs/{hidden.id}") == 404
    assert await _status(anon_client, "/content/shown/shown.jpg") == 401, (
        "a link opens nothing outside /s/<token>"
    )
    assert await _status(anon_client, "/s/not-a-token/item") == 404
    assert await _status(anon_client, f"/s/not-a-token/content/{shown.id}") == 404

    listed = await (await client.get(f"/api/share-links?collection_id={cid}")).get_json()
    assert [(link["id"], link["label"]) for link in listed["links"]] == [(link_id, "For the forum")]
    assert "token" not in listed["links"][0], "a token is readable only when it is made"


@pytest.mark.asyncio
async def test_a_link_stops_on_revoke_and_on_expiry(client, anon_client, db, library):
    shown = await _img(db, library, "shown")
    await db.commit()
    cid = await _collection(client, "Sketches", [shown.id])
    revoked_id, revoked = await _link(client, collection_id=cid)
    expiring_id, expiring = await _link(client, collection_id=cid, expires_at=FUTURE)
    assert await _status(anon_client, f"/s/{expiring}/item") == 200

    past = await client.patch(f"/api/share-links/{expiring_id}", json={
        "expires_at": "2020-01-01T00:00:00+00:00",
    })
    assert past.status_code == 400, "an expiry is in the future"
    await db.execute(update(ShareLink).where(ShareLink.id == expiring_id)
                     .values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    await db.commit()
    assert await _status(anon_client, f"/s/{expiring}/item") == 404
    assert await _status(anon_client, f"/s/{expiring}/content/{shown.id}") == 404

    assert (await client.delete(f"/api/share-links/{revoked_id}")).status_code == 204
    assert await _status(anon_client, f"/s/{revoked}/item") == 404
    assert await _status(anon_client, f"/s/{revoked}/thumbs/{shown.id}") == 404
    listed = await (await client.get(f"/api/share-links?collection_id={cid}")).get_json()
    assert [link["id"] for link in listed["links"]] == [expiring_id]
    assert listed["links"][0]["expired"] is True
    assert (await client.delete(f"/api/share-links/{revoked_id}")).status_code == 404


@pytest.mark.asyncio
async def test_a_link_waits_for_its_item_to_open(client, anon_client, db, library):
    shown = await _img(db, library, "shown")
    await db.commit()
    cid = await _collection(client, "Sketches", [shown.id])
    sharing = await client.put(f"/api/collections/{cid}/sharing", json={
        "releases": [{"everyone": True, "available_from": FUTURE}],
    })
    assert sharing.status_code == 200, await sharing.get_json()
    _, token = await _link(client, collection_id=cid)

    body = await (await anon_client.get(f"/s/{token}/item")).get_json()
    assert body["title"] == "Sketches" and body["opens_at"].startswith("2999-01-01")
    assert "images" not in body, "nothing of it before its date"
    assert await _status(anon_client, f"/s/{token}/content/{shown.id}") == 404


@pytest.mark.asyncio
async def test_a_post_link_shows_the_post(client, client_as, anon_client, db, library):
    shown = await _img(db, library, "shown")
    kept = await _img(db, library, "secretkept", kept_from_viewers=True)
    await db.commit()
    post = await (await client.post("/api/posts", json={
        "title": "Sketch dump", "body": "Hello **there**", "image_ids": [kept.id, shown.id],
    })).get_json()

    async with client_as("editor") as editor:
        _, token = await _link(editor, post_id=post["id"])
    body = await (await anon_client.get(f"/s/{token}/item")).get_json()
    assert (body["kind"], body["title"]) == ("post", "Sketch dump")
    assert body["body_html"] == "<p>Hello <strong>there</strong></p>"
    assert [i["id"] for i in body["images"]] == [shown.id]


@pytest.mark.asyncio
async def test_only_who_shares_an_item_makes_its_links(client, client_as, db, library):
    shown = await _img(db, library, "shown")
    await db.commit()
    cid = await _collection(client, "Mine", [shown.id])
    owners_link, _ = await _link(client, collection_id=cid)
    async with client_as("editor") as editor, client_as("viewer") as viewer:
        assert (await editor.post("/api/share-links", json={
            "collection_id": cid,
        })).status_code == 404, "someone the owner hasn't let change it makes no links"
        assert (await editor.get(f"/api/share-links?collection_id={cid}")).status_code == 404
        assert (await editor.delete(f"/api/share-links/{owners_link}")).status_code == 404
        assert (await viewer.post("/api/share-links", json={
            "collection_id": cid,
        })).status_code == 403

        me = (await (await editor.get("/api/auth/me")).get_json())["account"]
        shared = await client.put(f"/api/collections/{cid}/sharing", json={
            "editors": [{"username": me["username"]}], "releases": [],
        })
        assert shared.status_code == 200, await shared.get_json()
        theirs, _ = await _link(editor, collection_id=cid)
        listed = await (await editor.get(f"/api/share-links?collection_id={cid}")).get_json()
        assert {link["id"] for link in listed["links"]} == {owners_link, theirs}, (
            "its editors see all its links"
        )
        assert (await editor.delete(f"/api/share-links/{owners_link}")).status_code == 204, (
            "and turn off any of them, the owner's too"
        )
    owners_view = await (await client.get(f"/api/share-links?collection_id={cid}")).get_json()
    assert [link["id"] for link in owners_view["links"]] == [theirs], (
        "the owner sees and can turn off the links its editors make"
    )
    assert (await client.post("/api/share-links", json={
        "collection_id": cid, "post_id": 1,
    })).status_code == 400, "a link names one item"


@pytest.mark.asyncio
async def test_no_open_share_route_hands_out_a_picture_outside_its_item(
    app, client, anon_client, db, library,
):
    """Every route a link opens, called with a live link and a picture that
    isn't the item's to show, answers 404 and says nothing about it."""
    shown = await _img(db, library, "shown")
    kept = await _img(db, library, "secretkept", kept_from_viewers=True)
    outside = await _img(db, library, "secretoutside")
    await db.commit()
    cid = await _collection(client, "Sketches", [shown.id, kept.id])
    _, token = await _link(client, collection_id=cid)

    walked = 0
    for rule in app.url_map.iter_rules():
        if ROUTES.get(rule.endpoint) != OPEN or not rule.rule.startswith("/s/"):
            continue
        for hidden in (kept, outside):
            values = {"token": token, "image_id": hidden.id}
            _domain, url = rule.build(
                {k: v for k, v in values.items() if k in rule.arguments}, append_unknown=False,
            )
            resp = await anon_client.get(url)
            data = await resp.get_data()
            walked += 1
            assert _MARK not in data, f"{rule.endpoint} told of a picture it doesn't show"
            if "image_id" in rule.arguments:
                assert resp.status_code == 404, rule.endpoint
    assert walked >= 6, "the walk reached the item and both file routes"
