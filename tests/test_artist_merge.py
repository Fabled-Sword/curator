"""Merging two artists that are one creator: shared posts and sources fold
into the kept artist's, everything else moves, the merged name becomes an
alias, and the merged artist is gone."""

import pytest
from sqlalchemy import func, select

from backend.app.models import (
    Artist,
    ArtistAlias,
    ImageProvenance,
    ImageRecord,
    Post,
    PostAttachment,
    Source,
)
from backend.app.services.artist_merge import fold_artist_name
from tests.factories import make_image_async as _img

URL = "https://www.patreon.com/c/example"


def test_spellings_of_one_name_share_a_key():
    assert fold_artist_name("KASUGA MINORI") == fold_artist_name("KasugaMinori")
    assert fold_artist_name("kasuga-minori") == "kasugaminori"
    assert fold_artist_name("とい ペー") == "といペー"
    assert fold_artist_name("Wrenfield") != fold_artist_name("wrenfieldart")


async def _artist(db, name, slug, **kw):
    a = Artist(name=name, slug=slug, **kw)
    db.add(a)
    await db.flush()
    return a


async def _post(db, artist, epid, source=None):
    p = Post(artist_id=artist.id, external_post_id=epid, platform="patreon",
             source_id=source.id if source else None, post_title=None)
    db.add(p)
    await db.flush()
    return p


async def _picture(db, sha, artist, post):
    img = await _img(db, sha.ljust(64, "0"), artist_id=artist.id, primary_post_id=post.id)
    db.add(ImageProvenance(image_record_id=img.id, post_id=post.id))
    await db.flush()
    return img


def _attachment(post, artist, sha):
    return PostAttachment(post_id=post.id, artist_id=artist.id, sha256=sha.ljust(64, "0"),
                          path=f"/attachments/{sha}", original_filename="a.zip",
                          ext="zip", size_bytes=1)


async def _seed(db):
    keep = await _artist(db, "Example", "example")
    gone = await _artist(db, "example-art", "example-art")
    keep_src = Source(artist_id=keep.id, platform="patreon", url=URL)
    gone_src = Source(artist_id=gone.id, platform="patreon", url=URL)
    db.add_all([keep_src, gone_src])
    await db.flush()
    p1 = await _post(db, keep, "100", keep_src)
    p2 = await _post(db, keep, "200", keep_src)
    q1 = await _post(db, gone, "100", gone_src)
    q1.post_title = "Title only the duplicate had"
    q3 = await _post(db, gone, "300", gone_src)
    i1 = await _picture(db, "am1", keep, p1)
    j1 = await _picture(db, "am2", gone, q1)
    j3 = await _picture(db, "am3", gone, q3)
    db.add_all([_attachment(p1, keep, "zip1"), _attachment(q1, gone, "zip1"),
                _attachment(q1, gone, "zip2")])
    await db.flush()
    return keep, gone, {"p1": p1, "p2": p2, "q1": q1, "q3": q3, "i1": i1, "j1": j1, "j3": j3}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_merge_folds_shared_posts_and_sources_and_moves_the_rest(client, db):
    keep, gone, r = await _seed(db)
    keep_id, gone_id = keep.id, gone.id
    ids = {k: v.id for k, v in r.items()}
    await db.commit()

    resp = await client.get(f"/api/artists/{gone_id}/merge-preview", query_string={"into": keep_id})
    preview = await resp.get_json()
    assert (preview["pictures"], preview["posts"], preview["shared_posts"]) == (2, 2, 1)
    assert (preview["sources"], preview["shared_sources"]) == (1, 1)
    assert preview["keep"]["name"] == "Example" and preview["gone"]["name"] == "example-art"

    resp = await client.post(f"/api/artists/{gone_id}/merge", json={"into": keep_id})
    assert resp.status_code == 200
    db.expire_all()

    async def one(stmt):
        return (await db.execute(stmt)).all()

    assert await one(select(Artist.id).where(Artist.id == gone_id)) == []
    posts = await one(select(Post.external_post_id).where(Post.artist_id == keep_id))
    assert sorted(e for (e,) in posts) == ["100", "200", "300"]
    assert await one(select(Post.id).where(Post.id == ids["q1"])) == []
    assert await one(select(Post.post_title).where(Post.id == ids["p1"])) == [
        ("Title only the duplicate had",)
    ]

    pics = dict(await one(
        select(ImageRecord.id, ImageRecord.artist_id)
        .where(ImageRecord.id.in_([ids["j1"], ids["j3"]]))
    ))
    assert set(pics.values()) == {keep_id}
    assert await one(
        select(ImageRecord.primary_post_id).where(ImageRecord.id == ids["j1"])
    ) == [(ids["p1"],)]
    assert await one(
        select(ImageProvenance.post_id).where(ImageProvenance.image_record_id == ids["j1"])
    ) == [(ids["p1"],)]

    shas = await one(select(PostAttachment.sha256).where(PostAttachment.post_id == ids["p1"]))
    assert sorted(s[:4] for (s,) in shas) == ["zip1", "zip2"]

    sources = await one(select(Source.id, Source.artist_id).where(Source.url == URL))
    assert len(sources) == 1 and sources[0][1] == keep_id
    assert await db.scalar(
        select(func.count()).select_from(Post).where(Post.artist_id == gone_id)
    ) == 0

    assert dict(await one(select(ArtistAlias.key, ArtistAlias.artist_id))) == {
        "exampleart": keep_id,
    }
    names = await (await client.get(f"/api/artists/{keep_id}/aliases")).get_json()
    assert names == [{"key": "exampleart", "name": "example-art"}]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_merge_into_itself_or_a_missing_artist_is_refused(client, db):
    a = await _artist(db, "Solo", "solo")
    aid = a.id
    await db.commit()
    resp = await client.post(f"/api/artists/{aid}/merge", json={"into": aid})
    assert resp.status_code == 400
    resp = await client.post(f"/api/artists/{aid}/merge", json={"into": 999999})
    assert resp.status_code == 404
    resp = await client.post(f"/api/artists/{aid}/merge", json={})
    assert resp.status_code == 400
    assert (await db.execute(select(Artist.id).where(Artist.id == aid))).all() == [(aid,)]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_an_alias_can_be_removed(client, db):
    a = await _artist(db, "Holder", "holder")
    db.add(ArtistAlias(key="holderart", artist_id=a.id, name="holder-art"))
    await db.commit()
    resp = await client.delete(f"/api/artists/{a.id}/aliases/holderart")
    assert resp.status_code == 200
    assert await (await client.get(f"/api/artists/{a.id}/aliases")).get_json() == []
    resp = await client.delete(f"/api/artists/{a.id}/aliases/holderart")
    assert resp.status_code == 404
