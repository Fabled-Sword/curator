"""The possible-duplicates list: pairs holding the same posts, pairs whose
names fold alike, and pairs the operator called different left out."""

import pytest

from backend.app.models import Artist, Post
from backend.app.services.artist_duplicates import _keys, names_alike
from tests.factories import make_image_async as _img


def test_a_name_that_begins_another_is_alike():
    assert names_alike(_keys("Wrenfield", "wrenfield"), _keys("wrenfieldart", "wrenfieldart"))
    assert names_alike(_keys("KASUGA MINORI", "kasuga-minori"), _keys("KasugaMinori", "x"))
    assert not names_alike(_keys("Art", "art"), _keys("Artemis", "artemis"))
    assert not names_alike(_keys("Brann", "brann"), _keys("Morrow", "morrow"))


async def _artist(db, name, slug, **kw):
    a = Artist(name=name, slug=slug, **kw)
    db.add(a)
    await db.flush()
    return a


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pairs_are_listed_and_a_dismissed_pair_leaves(client, db):
    wrenfield = await _artist(db, "Wrenfield", "wrenfield")
    handle = await _artist(db, "wrenfieldart", "wrenfieldart")
    marisol = await _artist(db, "LaTintaDeMarisol", "latintademarisol")
    short = await _artist(db, "Marisol", "marisol")
    await _artist(db, "Unrelated", "unrelated")
    for epid in ("1", "2"):
        db.add_all([
            Post(artist_id=marisol.id, platform="patreon", external_post_id=epid),
            Post(artist_id=short.id, platform="patreon", external_post_id=epid),
        ])
    await _img(db, "dup1".ljust(64, "0"), artist_id=handle.id)
    ids = {"wrenfield": wrenfield.id, "handle": handle.id, "marisol": marisol.id, "short": short.id}
    await db.commit()

    body = await (await client.get("/api/artists/duplicates")).get_json()
    certain = [(p["a"]["id"], p["b"]["id"], p["shared_posts"]) for p in body["certain"]]
    assert certain == [(ids["marisol"], ids["short"], 2)]
    alike = {(p["a"]["id"], p["b"]["id"]): p["keep_id"] for p in body["alike"]}
    # The handle has the only picture, so it is the side to keep.
    assert alike == {(ids["wrenfield"], ids["handle"]): ids["handle"]}

    resp = await client.post("/api/artists/duplicates/dismiss",
                             json={"a": ids["handle"], "b": ids["wrenfield"]})
    assert resp.status_code == 200
    body = await (await client.get("/api/artists/duplicates")).get_json()
    assert body["alike"] == []
    assert len(body["certain"]) == 1

    resp = await client.post("/api/artists/duplicates/dismiss", json={"a": ids["marisol"], "b": 999999})
    assert resp.status_code == 404
