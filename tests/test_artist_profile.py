"""Artist profiles (services/artist_profile.py): editors write a bio, links, a
banner, an avatar and an own-work mark; everyone who can see the artist reads
them on the artist page. A profile shows a banner-tagged picture, never one
kept from viewers to a viewer, and nothing to a viewer who can't see the
artist."""

import pytest
from sqlalchemy import select, update

from backend.app import frontend
from backend.app.api import artist as artist_api
from backend.app.models import Artist, ImageRecord, Tag
from backend.app.models.tag import image_tag
from backend.app.services import gallery_service

pytestmark = pytest.mark.integration

# Every picture of the unreleased artist carries it, so any answer that
# hands one out, or the artist's profile, carries it too.
_MARK = b"secret"


@pytest.fixture
def library(tmp_path, monkeypatch):
    content, thumbs = tmp_path / "content", tmp_path / "thumbs"
    content.mkdir()
    thumbs.mkdir()
    # The picture routes serve from these, and picture URLs are built from them.
    for module in (frontend, gallery_service, artist_api):
        monkeypatch.setattr(module, "CONTENT_ROOT", content)
        monkeypatch.setattr(module, "THUMBS_DIR", thumbs)
    return content, thumbs


async def _artist(db, name: str) -> Artist:
    artist = Artist(name=name, slug=name)
    db.add(artist)
    await db.flush()
    return artist


async def _img(db, library, name: str, artist: Artist, mime="image/jpeg", **kw) -> ImageRecord:
    """A picture whose file holds `name` and whose thumbnail holds `name-thumb`."""
    content, thumbs = library
    sha = (name * 64)[:64]
    path = content / name / f"{name}.jpg"
    path.parent.mkdir()
    path.write_bytes(name.encode())
    thumb = thumbs / sha[:3] / f"{sha}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    thumb.write_bytes(f"{name}-thumb".encode())
    rec = ImageRecord(
        path=str(path), sha256=sha, size_bytes=len(name), mime=mime, width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown", artist_id=artist.id, **kw,
    )
    db.add(rec)
    await db.flush()
    return rec


async def _tag_banner(db, image: ImageRecord) -> None:
    banner = (await db.execute(
        select(Tag).where(Tag.is_system.is_(True), Tag.name == "banner")
    )).scalar_one()
    await db.execute(image_tag.insert().values(image_record_id=image.id, tag_id=banner.id))


async def _put(client, artist: Artist, **body):
    return await client.put(f"/api/artists/{artist.id}/profile", json=body)


async def _profile(c, artist: Artist) -> dict:
    resp = await c.get(f"/api/artist/{artist.slug}")
    assert resp.status_code == 200
    return (await resp.get_json())["profile"]


async def _get(c, url: str):
    resp = await c.get(url)
    return resp.status_code, await resp.get_data()


@pytest.mark.asyncio
async def test_an_editor_writes_a_profile_and_a_bad_one_is_refused(client, client_as, db, library):
    ink, other = await _artist(db, "ink"), await _artist(db, "other")
    cover = await _img(db, library, "cover", ink)
    theirs = await _img(db, library, "theirs", other)
    clip = await _img(db, library, "clip", ink, mime="video/mp4")
    kept = await _img(db, library, "kept", ink, kept_from_viewers=True)
    await db.commit()

    async with client_as("editor") as editor:
        resp = await _put(editor, ink, bio="Hello **there**", links=[
            {"label": "  My   shop ", "url": "https://shop.example/ink"},
            {"url": "http://example.org"},
        ], banner_image_id=cover.id, own_work=True)
        assert resp.status_code == 200, await resp.get_json()
        saved = await resp.get_json()
    assert saved["bio_html"] == "<p>Hello <strong>there</strong></p>"
    assert saved["links"] == [
        {"label": "My shop", "url": "https://shop.example/ink"},
        {"label": "", "url": "http://example.org"},
    ]
    assert (saved["banner_image_id"], saved["avatar_image_id"], saved["own_work"]) == (
        cover.id, None, True,
    )
    assert saved["banner_url"] == f"/api/artist/ink/banner?v={cover.id}"

    refused = {
        "bad_link_url": {"links": [{"url": "javascript:alert(1)"}]},
        "too_many_links": {"links": [{"url": f"https://example.org/{i}"} for i in range(11)]},
        "link_label_too_long": {"links": [{"label": "x" * 41, "url": "https://example.org"}]},
        "bio_too_long": {"bio": "x" * 4001},
        "not_this_artists_picture": {"avatar_image_id": theirs.id},
        "not_a_still_picture": {"avatar_image_id": clip.id},
        "kept_from_viewers": {"avatar_image_id": kept.id},
        "bad_own_work": {"own_work": "yes"},
    }
    for error, body in refused.items():
        resp = await _put(client, ink, **body)
        assert (resp.status_code, (await resp.get_json())["error"]) == (400, error), body
    after = await _profile(client, ink)
    assert (after["bio"], after["banner_image_id"], len(after["links"])) == (
        "Hello **there**", cover.id, 2,
    ), "a refused change leaves the profile as it was"

    pictures = (await (await client.get("/api/artist/ink/images")).get_json())["images"]
    assert {p["id"]: p["kept_from_viewers"] for p in pictures}[kept.id] is True, (
        "the profile's picture picker greys out what it can't use"
    )

    assert (await _put(client, ink, banner_image_id=None)).status_code == 200
    assert (await _profile(client, ink))["banner_url"] is None
    async with client_as("viewer") as viewer:
        assert (await _put(viewer, ink, bio="mine")).status_code == 403


@pytest.mark.asyncio
async def test_a_viewer_sees_the_profile_of_an_artist_it_can_see(client, client_as, db, library):
    ink = await _artist(db, "ink")
    shown = await _img(db, library, "shown", ink)
    banner = await _img(db, library, "banner", ink)
    await _tag_banner(db, banner)
    await db.commit()
    resp = await client.put(f"/api/artists/{ink.id}/releases", json={
        "releases": [{"everyone": True}],
    })
    assert resp.status_code == 200
    assert (await _put(
        client, ink, bio="Draws things", links=[{"label": "Shop", "url": "https://shop.example"}],
        banner_image_id=banner.id, avatar_image_id=shown.id,
    )).status_code == 200

    async with client_as("viewer") as viewer:
        seen = await _profile(viewer, ink)
        assert (seen["bio_html"], seen["links"]) == (
            "<p>Draws things</p>", [{"label": "Shop", "url": "https://shop.example"}],
        )
        assert "banner_image_id" not in seen, "picture ids are for editors"
        assert await _get(viewer, seen["banner_url"]) == (200, b"banner"), (
            "a banner-tagged picture is the profile's banner"
        )
        assert await _get(viewer, seen["avatar_url"]) == (200, b"shown-thumb")
        assert (await viewer.get(f"/api/gallery/image/{banner.id}")).status_code == 404, (
            "the gallery still keeps the banner out"
        )

        await db.execute(update(ImageRecord).where(ImageRecord.id == banner.id)
                         .values(kept_from_viewers=True))
        await db.commit()
        assert (await _profile(viewer, ink))["banner_url"] is None
        assert (await _get(viewer, "/api/artist/ink/banner"))[0] == 404, (
            "a picture kept from viewers is never a viewer's banner"
        )
    assert (await _get(client, "/api/artist/ink/banner"))[0] == 200, "editors still see it"


@pytest.mark.asyncio
async def test_a_viewer_gets_nothing_of_an_artist_it_cant_see(client, client_as, db, library):
    quiet = await _artist(db, "secretartist")
    picture = await _img(db, library, "secretpicture", quiet)
    await db.commit()
    assert (await _put(
        client, quiet, bio="secret bio", links=[{"url": "https://secret.example"}],
        banner_image_id=picture.id, avatar_image_id=picture.id,
    )).status_code == 200
    assert (await _get(client, "/api/artist/secretartist/avatar"))[0] == 200

    async with client_as("viewer") as viewer:
        for url in (
            "/api/artist/secretartist", "/api/artist/secretartist/banner",
            "/api/artist/secretartist/avatar",
        ):
            status, data = await _get(viewer, url)
            assert status == 404, url
            assert _MARK not in data, url


@pytest.mark.asyncio
async def test_a_merge_keeps_the_survivors_profile_and_fills_its_gaps(client, db, library):
    keep, gone = await _artist(db, "keep"), await _artist(db, "gone")
    keep_pic = await _img(db, library, "keeppic", keep)
    gone_pic = await _img(db, library, "gonepic", gone)
    await db.commit()
    kept_side = await _put(client, keep, bio="Kept bio", avatar_image_id=keep_pic.id)
    assert kept_side.status_code == 200
    assert (await _put(
        client, gone, bio="Gone bio", links=[{"url": "https://gone.example"}],
        banner_image_id=gone_pic.id, avatar_image_id=gone_pic.id, own_work=True,
    )).status_code == 200

    resp = await client.post(f"/api/artists/{gone.id}/merge", json={"into": keep.id})
    assert resp.status_code == 200, await resp.get_json()
    merged = await _profile(client, keep)
    assert (merged["bio"], merged["avatar_image_id"]) == ("Kept bio", keep_pic.id)
    assert (merged["banner_image_id"], merged["own_work"]) == (gone_pic.id, True)
    assert merged["links"] == [{"label": "", "url": "https://gone.example"}]
    assert (await _get(client, merged["banner_url"]))[0] == 200


async def _release_to_everyone(client, artist: Artist) -> None:
    resp = await client.put(f"/api/artists/{artist.id}/releases", json={
        "releases": [{"everyone": True}],
    })
    assert resp.status_code == 200, await resp.get_json()


@pytest.mark.asyncio
async def test_a_viewer_finds_own_work_first_with_its_avatar(client, client_as, db, library):
    """Browse › Artists and Home list the owner's own work first for a
    viewer, page by page, with each card's avatar; editors keep the plain
    name order."""
    names = ["amber", "birch", "cedar", "dune", "elm"]
    artists = {n: await _artist(db, n) for n in names}
    pics = {n: await _img(db, library, f"{n}pic", a) for n, a in artists.items()}
    kept_face = await _img(db, library, "keptface", artists["elm"])
    await db.commit()
    for artist in artists.values():
        await _release_to_everyone(client, artist)
    for name in ("cedar", "elm"):
        assert (await _put(client, artists[name], own_work=True)).status_code == 200
    cedar_face = await _put(client, artists["cedar"], avatar_image_id=pics["cedar"].id)
    assert cedar_face.status_code == 200
    assert (await _put(client, artists["elm"], avatar_image_id=kept_face.id)).status_code == 200
    await db.execute(update(ImageRecord).where(ImageRecord.id == kept_face.id)
                     .values(kept_from_viewers=True))
    await db.commit()

    async def walk(c) -> list[dict]:
        cards, cursor = [], None
        while True:
            query = "limit=2" + (f"&cursor={cursor}" if cursor else "")
            body = await (await c.get(f"/api/artists/directory?{query}")).get_json()
            cards += body["cards"]
            cursor = body["next_cursor"]
            if not cursor:
                return cards

    async with client_as("viewer") as viewer:
        cards = await walk(viewer)
        assert [c["name"] for c in cards] == ["cedar", "elm", "amber", "birch", "dune"]
        faces = {c["name"]: c["avatar_url"] for c in cards}
        assert faces["cedar"] == f"/api/artist/cedar/avatar?v={pics['cedar'].id}"
        assert faces["elm"] is None, "a picture kept from viewers is no viewer's avatar"
        assert [c["own_work"] for c in cards[:3]] == [True, True, False]

        home = await (await viewer.get("/api/home")).get_json()
        assert {a["name"] for a in home["artists"][:2]} == {"cedar", "elm"}
        assert {a["name"]: a["avatar_url"] for a in home["artists"]}["cedar"] == faces["cedar"]

    editors = [c["name"] for c in await walk(client)]
    assert editors == names, "editors' directory stays in name order"
    assert {c["name"]: c["avatar_url"] for c in await walk(client)}["elm"] is not None
