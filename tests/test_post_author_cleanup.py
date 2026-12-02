"""Removing an artist's posts by chosen posters.

Real Postgres: the conditions read `raw_metadata->>'author_id'`, which only the
database can evaluate. The test that matters runs preview and apply on one
fixture and asserts they agree AND that the rows went.
"""

import pytest
from sqlalchemy import func, select

from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    Post,
    PostAttachment,
    Source,
)
from backend.app.services import post_author_cleanup as cleanup

pytestmark = pytest.mark.integration

JAKE = "id:8"


def _image(db, artist, tmp_path, name, post):
    f = tmp_path / f"{name}.png"
    f.write_bytes(b"x")
    img = ImageRecord(
        artist_id=artist.id, path=str(f), sha256=name.ljust(64, "0"),
        size_bytes=1, mime="image/png", origin="downloaded", primary_post_id=post.id,
    )
    db.add(img)
    db.flush()
    return img


def _post(db, source, mid, raw, **extra):
    p = Post(
        source_id=source.id, artist_id=source.artist_id, external_post_id=mid,
        raw_metadata=raw, **extra,
    )
    db.add(p)
    db.flush()
    return p


def _fixture(db, tmp_path):
    """Wrenfield's post, two of Jake's (one sharing an image with Wrenfield's), an
    old post with no poster, a post that names its poster without an id, and a
    grouped post that took in Wrenfield's and Jake's."""
    artist = Artist(name="Wrenfield", slug="wrenfield-posters")
    db.add(artist)
    db.flush()
    src = Source(artist_id=artist.id, platform="discord", url="https://discord.com/channels/1/2")
    db.add(src)
    db.flush()
    todd = _post(db, src, "10", {"author": "wrenfield", "author_name": "Wrenfield", "author_id": "1"})
    jake1 = _post(db, src, "11", {"author": "jakeboii", "author_id": "8"})
    jake2 = _post(db, src, "12", {"author": "jakeboii", "author_name": "Jake", "author_id": "8"})
    old = _post(db, src, "13", {"category": "discord"})
    named = _post(db, src, "14", {"author": "Tobin"})
    drop = _post(db, src, "fc-drop:10", None, synthesized_by="discord_drop")
    todd.absorbed_by_post_id = drop.id
    jake1.absorbed_by_post_id = drop.id

    art = _image(db, artist, tmp_path, "art", todd)
    meme = _image(db, artist, tmp_path, "meme", jake1)
    shared = _image(db, artist, tmp_path, "shared", jake2)
    legacy = _image(db, artist, tmp_path, "legacy", old)
    db.add_all([
        ImageProvenance(image_record_id=shared.id, post_id=todd.id, source_id=src.id),
        ImageProvenance(image_record_id=art.id, post_id=drop.id, source_id=src.id),
        ImageProvenance(image_record_id=meme.id, post_id=drop.id, source_id=src.id),
        PostAttachment(
            post_id=jake2.id, artist_id=artist.id, sha256="z" * 64,
            path="/store/z/f.zip", original_filename="f.zip", ext=".zip", size_bytes=1,
        ),
    ])
    db.commit()
    return artist, {
        "todd": todd.id, "jake1": jake1.id, "jake2": jake2.id, "old": old.id,
        "named": named.id, "drop": drop.id, "art": art.id, "meme": meme.id,
        "shared": shared.id, "legacy": legacy.id,
    }


def test_the_list_names_each_poster_once_by_id_and_counts_the_unnamed(db_sync, tmp_path):
    """Jake's two records show two names ("jakeboii", "Jake") under one id: one
    row. A record with only `author` is keyed by that name. The grouped post
    and the post that names nobody aren't anyone's."""
    artist, _ = _fixture(db_sync, tmp_path)

    listed = cleanup.posters(db_sync, artist_id=artist.id)
    assert [(p["key"], p["posts"]) for p in listed["posters"]] == [
        (JAKE, 2), ("name:tobin", 1), ("id:1", 1),
    ]  # most posts first, then by name: Tobin before Wrenfield
    assert listed["unknown_posts"] == 1


def test_preview_matches_apply_and_the_rows_go(db_sync, tmp_path):
    artist, ids = _fixture(db_sync, tmp_path)

    projected = cleanup.preview(db_sync, artist_id=artist.id, keys=[JAKE])
    done = cleanup.apply(db_sync, artist_id=artist.id, keys=[JAKE], content_root=tmp_path)
    assert projected["posts"] == done["posts_deleted"] == 2
    assert projected["images"] == done["images_deleted"] == 1  # the meme only
    assert projected["attachments"] == done["attachments_deleted"] == 1
    assert projected["grouped"] == done["grouped_deleted"] == 1

    post_ids = set(db_sync.execute(
        select(Post.id).where(Post.artist_id == artist.id)).scalars())
    assert post_ids == {ids["todd"], ids["old"], ids["named"]}
    image_ids = set(db_sync.execute(
        select(ImageRecord.id).where(ImageRecord.id.in_(
            [ids["art"], ids["meme"], ids["shared"], ids["legacy"]]))
    ).scalars())
    # The meme was only Jake's. The shared piece is also on Wrenfield's post, and
    # the grouped post's link to the art was never what kept it.
    assert image_ids == {ids["art"], ids["shared"], ids["legacy"]}
    assert not (tmp_path / "meme.png").exists()
    # Wrenfield's message is back in the feed, for the sweep to regroup.
    assert db_sync.get(Post, ids["todd"]).absorbed_by_post_id is None
    assert db_sync.execute(select(func.count(PostAttachment.id)).where(
        PostAttachment.sha256 == "z" * 64)).scalar_one() == 0


def test_another_artists_posts_by_the_same_poster_stay(db_sync, tmp_path):
    artist, _ = _fixture(db_sync, tmp_path)
    other = Artist(name="Elsewhere", slug="elsewhere-posters")
    db_sync.add(other)
    db_sync.flush()
    src = Source(artist_id=other.id, platform="discord", url="https://discord.com/channels/3/4")
    db_sync.add(src)
    db_sync.flush()
    kept = _post(db_sync, src, "20", {"author": "jakeboii", "author_id": "8"})
    db_sync.commit()

    cleanup.apply(db_sync, artist_id=artist.id, keys=[JAKE], content_root=tmp_path)
    assert db_sync.get(Post, kept.id) is not None


def test_choosing_nobody_is_refused(db_sync, tmp_path):
    artist, _ = _fixture(db_sync, tmp_path)
    with pytest.raises(cleanup.PostAuthorCleanupError):
        cleanup.preview(db_sync, artist_id=artist.id, keys=[])


def test_the_token_changes_with_the_counts_and_with_who_was_chosen():
    base = {"keys": [JAKE], "posts": 2, "images": 1}
    token = cleanup.confirm_token(base)
    assert token.startswith("remove-2-posts-1-images-")
    assert cleanup.confirm_token({**base, "posts": 3}) != token
    assert cleanup.confirm_token({**base, "keys": ["id:9"]}) != token


@pytest.mark.asyncio
async def test_remove_needs_the_token_the_preview_gave(client, db):
    artist = Artist(name="Lumen", slug="lumen-posters")
    db.add(artist)
    await db.flush()
    src = Source(artist_id=artist.id, platform="discord", url="https://discord.com/channels/5/6")
    db.add(src)
    await db.flush()
    db.add(Post(source_id=src.id, artist_id=artist.id, external_post_id="1",
                raw_metadata={"author": "someone", "author_id": "77"}))
    await db.commit()
    base = f"/api/artists/{artist.id}/posters"

    listed = await (await client.get(base)).get_json()
    assert [p["key"] for p in listed["posters"]] == ["id:77"]

    preview = await (await client.get(
        f"{base}/preview", query_string={"poster": "id:77"})).get_json()
    assert preview["posts"] == 1

    wrong = await client.post(f"{base}/remove", json={"posters": ["id:77"], "confirm": "x"})
    assert wrong.status_code == 409
    right = await client.post(
        f"{base}/remove", json={"posters": ["id:77"], "confirm": preview["confirm_token"]})
    assert (await right.get_json())["posts_deleted"] == 1
