"""Posts (api/release_posts.py): an editor writes one, chooses its pictures
and cover, and releases it to audiences from a date. A viewer reads a post,
and sees its pictures, only once a release that reaches it has opened."""

import pytest

from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration

LATER = "2999-01-01T00:00:00+00:00"


async def _pictures(db, *names, **kw):
    out = [await _img(db, (n * 64)[:64], **kw) for n in names]
    await db.commit()
    return out


async def _post(client, title="Sketch dump", **fields) -> dict:
    resp = await client.post("/api/posts", json={"title": title, **fields})
    assert resp.status_code == 201, await resp.get_json()
    return await resp.get_json()


async def _release(client, post_id: int, releases: list[dict]) -> dict:
    resp = await client.put(f"/api/posts/{post_id}/releases", json={"releases": releases})
    assert resp.status_code == 200, await resp.get_json()
    return await resp.get_json()


async def _username(c) -> str:
    return (await (await c.get("/api/auth/me")).get_json())["account"]["username"]


async def _seen(c, image_id: int) -> bool:
    return (await c.get(f"/api/gallery/image/{image_id}")).status_code == 200


@pytest.mark.asyncio
async def test_an_editor_writes_a_post_and_orders_its_pictures(client, db):
    a, b, c = await _pictures(db, "a", "b", "c")
    post = await _post(client, body="Hello **there**", image_ids=[b.id, a.id, b.id])
    assert [i["id"] for i in post["images"]] == [b.id, a.id], "duplicates dropped, order kept"
    assert post["status"] == "draft" and post["releases"] == []
    assert post["body_html"] == "<p>Hello <strong>there</strong></p>"
    assert post["cover"]["id"] == b.id, "without a chosen cover, the first picture"

    added = await (await client.post(
        f"/api/posts/{post['id']}/images", json={"image_ids": [c.id, a.id, 999_999]},
    )).get_json()
    assert [i["id"] for i in added["images"]] == [b.id, a.id, c.id]
    assert (added["added"], added["unknown"]) == (1, 1)

    cover = await client.patch(f"/api/posts/{post['id']}", json={"cover_image_id": c.id})
    assert (await cover.get_json())["cover"]["id"] == c.id
    outside = await client.patch(f"/api/posts/{post['id']}", json={"cover_image_id": 999_999})
    assert outside.status_code == 400, "the cover is one of the post's pictures"

    reordered = await (await client.put(
        f"/api/posts/{post['id']}/images", json={"image_ids": [a.id, b.id]},
    )).get_json()
    assert [i["id"] for i in reordered["images"]] == [a.id, b.id]
    assert reordered["cover_image_id"] is None, "a cover taken out of the post is cleared"

    blank = await client.patch(f"/api/posts/{post['id']}", json={"title": "  "})
    assert blank.status_code == 400
    listed = await (await client.get("/api/posts?q=SKETCH")).get_json()
    assert [p["id"] for p in listed["posts"]] == [post["id"]], "the title search ignores case"
    assert (await (await client.get("/api/posts?q=nothing")).get_json())["posts"] == []

    assert (await client.delete(f"/api/posts/{post['id']}")).status_code == 204
    assert (await client.get(f"/api/posts/{post['id']}")).status_code == 404
    assert await _seen(client, a.id), "deleting a post keeps its pictures"


@pytest.mark.asyncio
async def test_a_viewer_reads_a_post_only_once_its_release_reaches_it(client, client_as, db):
    (inside,) = await _pictures(db, "inside")
    (kept,) = await _pictures(db, "kept", kept_from_viewers=True)
    post = await _post(client, image_ids=[inside.id, kept.id])
    pid = post["id"]
    group = (await (await client.post(
        "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]

    async with client_as("viewer") as patron, client_as("viewer") as other:
        put = await client.put(f"/api/people/groups/{group['id']}/members", json={
            "user_ids": [(await (await patron.get("/api/auth/me")).get_json())["account"]["id"]],
        })
        assert put.status_code == 200, await put.get_json()

        async def reads(c) -> bool:
            listed = await (await c.get("/api/posts")).get_json()
            found = (await c.get(f"/api/posts/{pid}")).status_code == 200
            assert found == (pid in [p["id"] for p in listed["posts"]])
            return found

        assert not await reads(patron), "a draft is for editors only"
        assert not await _seen(patron, inside.id), "a draft opens none of its pictures"

        scheduled = await _release(client, pid, [{"everyone": True, "available_from": LATER}])
        assert scheduled["status"] == "scheduled"
        assert not await reads(patron) and not await reads(other), "not before its date"

        await _release(client, pid, [
            {"group_id": group["id"]}, {"everyone": True, "available_from": LATER},
        ])
        assert await reads(patron), "the group has early access"
        assert not await reads(other), "everyone else waits for the later date"
        assert await _seen(patron, inside.id), "a released post opens its pictures"
        assert not await _seen(other, inside.id)

        body = await (await patron.get(f"/api/posts/{pid}")).get_json()
        assert [i["id"] for i in body["images"]] == [inside.id], "a kept picture stays hidden"
        assert "body" not in body and "releases" not in body, "a reader gets the rendered text"
        assert not await _seen(patron, kept.id)

        await _release(client, pid, [{"username": await _username(other)}])
        assert await reads(other) and not await reads(patron), "a release names its audience"

        # Writing and releasing posts is for editors.
        for method, url, payload in (
            ("POST", "/api/posts", {"title": "Mine"}),
            ("PATCH", f"/api/posts/{pid}", {"title": "x"}),
            ("PUT", f"/api/posts/{pid}/releases", {"releases": []}),
        ):
            assert (await other.open(url, method=method, json=payload)).status_code == 403

    async with client_as("editor") as editor:
        listed = await (await editor.get("/api/posts?status=released")).get_json()
        assert [p["id"] for p in listed["posts"]] == [pid], "editors see every post"
        assert (await (await editor.get("/api/posts?status=draft")).get_json())["posts"] == []
        assert (await editor.get("/api/posts?status=gone")).status_code == 400
