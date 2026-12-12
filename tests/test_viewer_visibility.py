"""What an account without `curate` sees (services/visibility.py): pictures
whose artist, or a collection of an editor's, is released to it and has
opened; never one kept from viewers or a banner. Editors and admins see
everything. A walk over every route a viewer may call checks that none
answers with a picture it can't see, or with that picture's artist, post
or tag, and that none changes it. A series is the one place a viewer learns
a hidden picture exists: it shows the page blurred and locked
(tests/test_series_locked.py), without anything that says which picture."""

from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from werkzeug.routing import IntegerConverter, PathConverter

from backend.app import frontend
from backend.app.capabilities import OPEN, ROUTES, allows
from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    PictureText,
    Post,
    ReleasePost,
    ReleasePostImage,
    Tag,
    TagKind,
)
from backend.app.models.series_page import SeriesPage
from backend.app.models.tag import image_tag
from backend.app.services import gallery_service

pytestmark = pytest.mark.integration

LATER = "2999-01-01T00:00:00+00:00"


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Library and thumbnail folders the file routes serve from."""
    content, thumbs = tmp_path / "content", tmp_path / "thumbs"
    content.mkdir()
    thumbs.mkdir()
    # The file routes serve from these, and picture URLs are built from them.
    for module in (frontend, gallery_service):
        monkeypatch.setattr(module, "CONTENT_ROOT", content)
        monkeypatch.setattr(module, "THUMBS_DIR", thumbs)
    return content, thumbs


async def _artist(db, name: str) -> Artist:
    artist = Artist(name=name, slug=name)
    db.add(artist)
    await db.flush()
    return artist


async def _img(db, library, name: str, artist: Artist | None, **kw) -> ImageRecord:
    """A picture whose file, thumbnail, path and sha256 all carry `name`, so
    a response that hands any of them out contains `name`."""
    content, thumbs = library
    sha = (name * 64)[:64]
    path = content / name / f"{name}.jpg"
    path.parent.mkdir()
    path.write_bytes(name.encode())
    thumb = thumbs / sha[:3] / f"{sha}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    thumb.write_bytes(name.encode())
    rec = ImageRecord(
        path=str(path), sha256=sha, size_bytes=len(name), mime="image/jpeg",
        width=1, height=1, origin="imported_filesystem", integrity_status="unknown",
        artist_id=artist.id if artist else None, **kw,
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


async def _ids(c, query: str = "") -> set[int]:
    body = await (await c.get(f"/api/gallery/scroll?limit=100{query}")).get_json()
    return {i["id"] for i in body["images"]}


async def _me(c) -> dict:
    return (await (await c.get("/api/auth/me")).get_json())["account"]


async def _release(client, artist: Artist, releases: list[dict]):
    resp = await client.put(f"/api/artists/{artist.id}/releases", json={"releases": releases})
    assert resp.status_code == 200, await resp.get_json()


@pytest.mark.asyncio
async def test_a_viewer_sees_released_artists_and_never_a_kept_picture_or_banner(
    client, client_as, db, library,
):
    ink, quiet = await _artist(db, "ink"), await _artist(db, "quiet")
    seen = await _img(db, library, "seen", ink)
    kept = await _img(db, library, "kept", ink, kept_from_viewers=True)
    chrome = await _img(db, library, "chrome", ink)
    unreleased = await _img(db, library, "unreleased", quiet)
    orphan = await _img(db, library, "orphan", None)
    banner = (await db.execute(
        select(Tag).where(Tag.is_system.is_(True), Tag.name == "banner")
    )).scalar_one()
    await db.execute(image_tag.insert().values(image_record_id=chrome.id, tag_id=banner.id))
    await db.commit()
    await _release(client, ink, [{"everyone": True}])

    everything = {seen.id, kept.id, chrome.id, unreleased.id, orphan.id}
    assert await _ids(client, "&include_hidden=1") == everything
    async with client_as("editor") as editor:
        assert await _ids(editor, "&include_hidden=1") == everything, "editors see everything"
    async with client_as("viewer") as viewer:
        assert await _ids(viewer) == {seen.id}
        assert await _ids(viewer, "&include_hidden=1") == {seen.id}
        count = await (await viewer.get("/api/gallery/facets")).get_json()
        assert count["total"] == 1
        for hidden in (kept, chrome, unreleased, orphan):
            assert (await viewer.get(f"/api/gallery/image/{hidden.id}")).status_code == 404
        detail = await (await viewer.get(f"/api/gallery/image/{seen.id}")).get_json()
        assert detail["neighbors"] == {"prev_id": None, "next_id": None}, (
            "no neighbour it can't see"
        )

        # Files: a viewer gets only the files of pictures it can see.
        content_url, thumb_url = detail["image_url"], detail["thumbnail_url"]
        assert (await viewer.get(content_url)).status_code == 200
        assert (await viewer.get(thumb_url)).status_code == 200
        for hidden, name in ((kept, "kept"), (unreleased, "unreleased")):
            assert (await viewer.get(f"/content/{name}/{name}.jpg")).status_code == 404
            sha = hidden.sha256
            assert (await viewer.get(f"/thumbs/{sha[:3]}/{sha}.jpg")).status_code == 404
    assert (await client.get("/content/unreleased/unreleased.jpg")).status_code == 200


@pytest.mark.asyncio
async def test_a_release_opens_on_its_date_and_only_to_its_audience(
    client, client_as, db, library,
):
    early = await _artist(db, "early")
    pic = await _img(db, library, "early", early)
    await db.commit()
    group = (await (await client.post(
        "/api/people/groups", json={"name": "Patrons"})).get_json())["group"]

    async with client_as("viewer") as patron, client_as("viewer") as other:
        me = await _me(patron)
        put = await client.put(
            f"/api/people/groups/{group['id']}/members", json={"user_ids": [me["id"]]},
        )
        assert put.status_code == 200, await put.get_json()

        await _release(client, early, [{"group_id": group["id"], "available_from": LATER}])
        assert await _ids(patron) == set(), "a release from a later date hasn't opened"

        await _release(client, early, [
            {"group_id": group["id"]}, {"everyone": True, "available_from": LATER},
        ])
        assert await _ids(patron) == {pic.id}, "the group has early access"
        assert await _ids(other) == set(), "everyone else waits for the later date"

        await _release(client, early, [{"username": (await _me(other))["username"]}])
        assert await _ids(other) == {pic.id}
        assert await _ids(patron) == set(), "a release names its audience exactly"


@pytest.mark.asyncio
async def test_a_collection_opens_its_pictures_only_when_an_editor_owns_it(
    client, client_as, db, library,
):
    quiet = await _artist(db, "quiet")
    inside = await _img(db, library, "inside", quiet)
    await db.commit()
    made = await client.post("/api/collections", json={"name": "Sketches"})
    cid = (await made.get_json())["id"]
    added = await client.post(f"/api/collections/{cid}/images", json={"image_ids": [inside.id]})
    assert added.status_code == 200

    async with client_as("viewer") as viewer, client_as("viewer") as friend:
        assert await _ids(viewer) == set()
        assert (await viewer.get(f"/api/gallery/scroll?collection_id={cid}")).status_code == 404

        mine = await viewer.post("/api/collections", json={"name": "Mine"})
        mine_id = (await mine.get_json())["id"]
        took = await (await viewer.post(
            f"/api/collections/{mine_id}/images", json={"image_ids": [inside.id]},
        )).get_json()
        assert (took["added"], took["unknown"]) == (0, 1), "a viewer adds only what it sees"

        username = (await _me(viewer))["username"]
        shared = await client.put(f"/api/collections/{cid}/sharing", json={
            "editors": [], "releases": [{"username": username}],
        })
        assert shared.status_code == 200, await shared.get_json()
        assert await _ids(viewer) == {inside.id}, "an editor's shared collection opens it"
        assert await _ids(viewer, f"&collection_id={cid}") == {inside.id}
        cards = await (await viewer.get("/api/collections")).get_json()
        card = next(c for c in cards if c["id"] == cid)
        assert (card["count"], card["cover"]["id"]) == (1, inside.id)

        # The viewer puts it in its own collection and shares that: the friend
        # sees the collection but not the picture, since a viewer's share
        # opens nothing.
        took = await (await viewer.post(
            f"/api/collections/{mine_id}/images", json={"image_ids": [inside.id]},
        )).get_json()
        assert took["added"] == 1
        friend_name = (await _me(friend))["username"]
        await viewer.put(f"/api/collections/{mine_id}/sharing", json={
            "editors": [], "releases": [{"username": friend_name}],
        })
        assert await _ids(friend, f"&collection_id={mine_id}") == set()
        cards = await (await friend.get("/api/collections")).get_json()
        card = next(c for c in cards if c["id"] == mine_id)
        assert (card["count"], card["cover"]) == (0, None)


# Query strings for routes that need one to reach what they're given.
_QUERY = {
    "gallery.similar": "similar_to={image}",
    "gallery.share_zip": "ids={image}",
    "gallery.scroll": "include_hidden=1",
    "tags.autocomplete": "q=secre",
    "artists.autocomplete": "q=secre",
}

# Routes the walk leaves out: describe/status asks the ML libraries what the
# description model supports, and the test suite runs without them.
_NOT_WALKED = frozenset({"gallery.describe_status"})

# Requests that act on a selection of pictures. Given the hidden one, each
# must act on nothing and say nothing about it.
_SELECTIONS = (
    "tags.common_tags", "tags.bulk_add_tag", "tags.bulk_remove_tag",
    "suggestions.bulk_suggestions", "suggestions.per_image_suggestions",
    "suggestions.bulk_accept_suggestion",
)

# Every name below carries it, so any answer that mentions the hidden
# picture, its file, its artist, its post, its tag or the unreleased post it
# is in carries it. Its series doesn't: a series shows a viewer its locked
# pages by design, so the walk checks that the series answers say nothing
# more about the picture than that a page is there.
_MARK = b"secret"


@dataclass
class _Hidden:
    image: ImageRecord
    artist: Artist
    tag: Tag
    series: Tag
    post: Post
    draft: ReleasePost


async def _hidden(db, library) -> _Hidden:
    artist = await _artist(db, "secretartist")
    post = Post(artist_id=artist.id, external_post_id="secretpost", platform="patreon",
                post_title="secretpost")
    db.add(post)
    await db.flush()
    image = await _img(db, library, "secretpicture", artist, primary_post_id=post.id)
    tag = Tag(name="secrettag", kind=TagKind.general)
    series = Tag(name="teaserseries", kind=TagKind.series)
    db.add_all([tag, series])
    await db.flush()
    await db.execute(image_tag.insert().values(image_record_id=image.id, tag_id=tag.id))
    db.add(ImageProvenance(image_record_id=image.id, post_id=post.id))
    db.add(SeriesPage(series_tag_id=series.id, image_id=image.id, page_number=1))
    draft = ReleasePost(title="secretdraft", body="secretwords")
    db.add(draft)
    await db.flush()
    db.add(ReleasePostImage(release_post_id=draft.id, image_id=image.id, position=0))
    await db.commit()
    return _Hidden(image, artist, tag, series, post, draft)


def _url(rule, h: _Hidden) -> str:
    values = {}
    for arg in rule.arguments:
        conv = rule._converters[arg]
        if isinstance(conv, IntegerConverter):
            if "artist" in arg:
                values[arg] = h.artist.id
            elif rule.endpoint.startswith("release_posts."):
                values[arg] = h.draft.id
            elif "post" in arg:
                values[arg] = h.post.id
            elif "tag" in arg:
                values[arg] = h.series.id if rule.rule.startswith("/api/series") else h.tag.id
            else:
                values[arg] = h.image.id
        elif isinstance(conv, PathConverter):
            sha = h.image.sha256
            values[arg] = (
                f"{sha[:3]}/{sha}.jpg" if rule.endpoint.endswith("thumb")
                else "secretpicture/secretpicture.jpg"
            )
        else:
            values[arg] = h.artist.slug if "slug" in arg else str(h.image.id)
    _domain, url = rule.build(values, append_unknown=False)
    query = _QUERY.get(rule.endpoint, "").format(image=h.image.id)
    return f"{url}?{query}" if query else url


def _viewer_rules(app, methods: set[str]):
    for rule in app.url_map.iter_rules():
        need = ROUTES.get(rule.endpoint)
        if not (methods & rule.methods) or need in (None, OPEN):
            continue
        if allows("viewer", True, need) and rule.endpoint not in _NOT_WALKED:
            yield rule


@pytest.mark.asyncio
async def test_no_route_a_viewer_can_call_hands_out_a_picture_it_cant_see(
    app, client_as, db, library,
):
    h = await _hidden(db, library)

    leaks, broke, walked = {}, {}, 0
    async with client_as("viewer", can_tag=True) as viewer:
        for rule in _viewer_rules(app, {"GET"}):
            walked += 1
            url = _url(rule, h)
            resp = await viewer.get(url)
            body = await resp.get_data(as_text=False)
            if resp.status_code >= 500:
                broke[rule.endpoint] = resp.status_code
            elif _MARK in body:
                leaks[rule.endpoint] = url

        # A change to the hidden picture, by its id or in a selection.
        tagged_before = await _tags_of(db, h.image.id)
        acted = {}
        for rule in _viewer_rules(app, {"POST", "DELETE", "PATCH", "PUT"}):
            by_id = "image_id" in rule.arguments
            if not by_id and rule.endpoint not in _SELECTIONS:
                continue
            method = next(m for m in ("POST", "DELETE", "PATCH", "PUT") if m in rule.methods)
            resp = await viewer.open(_url(rule, h), method=method, json={
                "image_ids": [h.image.id], "tag_id": h.tag.id, "kept": True,
            })
            body = await resp.get_data(as_text=False)
            if resp.status_code >= 500:
                broke[rule.endpoint] = resp.status_code
            elif _MARK in body:
                leaks[rule.endpoint] = rule.rule
            elif by_id and resp.status_code != 404:
                acted[rule.endpoint] = resp.status_code

    assert walked > 20, "the walk reached the viewer's routes"
    assert (leaks, broke, acted) == ({}, {}, {}), (
        f"routes that tell a viewer about what it can't see: {leaks}; "
        f"routes that failed for a viewer: {broke}; "
        f"routes that acted on a picture it can't see instead of a 404: {acted}"
    )
    assert await _tags_of(db, h.image.id) == tagged_before, (
        "a viewer's selection changed the tags of a picture it can't see"
    )


async def _tags_of(db, image_id: int) -> set[int]:
    # A plain SELECT reads what is committed now; nothing in the session is
    # expired, so the walk's objects keep their loaded ids.
    rows = await db.execute(
        select(image_tag.c.tag_id).where(image_tag.c.image_record_id == image_id)
    )
    return set(rows.scalars())


@pytest.mark.asyncio
async def test_a_viewer_finds_only_the_tags_artists_and_series_it_can_see(
    client, client_as, db, library,
):
    h = await _hidden(db, library)
    ink = await _artist(db, "ink")
    shown = await _img(db, library, "shown", ink)
    await db.execute(image_tag.insert().values(image_record_id=shown.id, tag_id=h.tag.id))
    db.add(SeriesPage(series_tag_id=h.series.id, image_id=shown.id, page_number=2))
    await db.commit()
    await _release(client, ink, [{"everyone": True}])

    async with client_as("viewer") as viewer:
        cards = (await (await viewer.get("/api/tags/directory?q=secret")).get_json())["cards"]
        assert [(c["name"], c["image_count"]) for c in cards] == [("secrettag", 1)]
        hits = await (await viewer.get("/api/tags/autocomplete?q=secret")).get_json()
        assert [(t["name"], t["image_count"]) for t in hits] == [("secrettag", 1)]
        names = await (await viewer.get("/api/artists/names")).get_json()
        assert [a["name"] for a in names] == ["ink"]
        assert (await viewer.get("/api/artist/secretartist")).status_code == 404
        series = (await (await viewer.get("/api/series")).get_json())["series"]
        assert [(s["name"], s["page_count"], s["total_pages"]) for s in series] == [
            ("teaserseries", 1, 2)
        ], "the hidden page counts as a locked page, not one it can open"
        pages = await (await viewer.get(f"/api/series/{h.series.id}/pages")).get_json()
        assert [(p["locked"], p.get("image_id")) for p in pages["pages"]] == [
            (True, None), (False, shown.id),
        ]
        assert (await viewer.get(f"/api/provenance/post/{h.post.id}")).status_code == 404

    everything = await (await client.get("/api/tags/directory?q=secret")).get_json()
    assert [c["image_count"] for c in everything["cards"] if c["name"] == "secrettag"] == [2], (
        "editors count everything"
    )


def _vec(lean: float) -> list[float]:
    """A SigLIP-sized embedding pointing a little away from the first axis;
    a larger `lean` points further away."""
    v = [0.0] * 1152
    v[0], v[1] = 1.0, lean
    return v


@pytest.mark.asyncio
async def test_similar_pictures_and_description_search_hold_only_what_a_viewer_can_see(
    client, client_as, db, library,
):
    """The walk asks for pictures like a hidden one; here a viewer starts
    from one it can see, and the hidden pictures are the nearest."""
    ink, quiet = await _artist(db, "ink"), await _artist(db, "quiet")
    start = await _img(db, library, "start", ink, siglip_embedding=_vec(0.0))
    kept = await _img(db, library, "kept", ink, siglip_embedding=_vec(0.01),
                      kept_from_viewers=True)
    unreleased = await _img(db, library, "unreleased", quiet, siglip_embedding=_vec(0.02))
    far = await _img(db, library, "far", ink, siglip_embedding=_vec(0.5))
    await db.commit()
    await _release(client, ink, [{"everyone": True}])

    url = f"/api/gallery/similar?similar_to={start.id}&limit=10"
    everything = [i["id"] for i in (await (await client.get(url)).get_json())["images"]]
    assert everything == [kept.id, unreleased.id, far.id], "editors get every neighbour"
    async with client_as("viewer") as viewer:
        body = await (await viewer.get(url)).get_json()
        assert [i["id"] for i in body["images"]] == [far.id]
        uid = (await _me(viewer))["id"]

    found = await gallery_service.GalleryService(db, uid).describe(_vec(0.0), limit=10)
    assert [i.id for i in found] == [start.id, far.id]


@pytest.mark.asyncio
async def test_a_words_search_finds_only_pictures_a_viewer_can_see(
    client, client_as, db, library,
):
    ink, quiet = await _artist(db, "ink"), await _artist(db, "quiet")
    seen = await _img(db, library, "seen", ink)
    kept = await _img(db, library, "kept", ink, kept_from_viewers=True)
    unreleased = await _img(db, library, "unreleased", quiet)
    for pic in (seen, kept, unreleased):
        db.add(PictureText(image_record_id=pic.id, reader="ppocr", model="m", text="SECRET WORD"))
    await db.commit()
    await _release(client, ink, [{"everyone": True}])

    assert await _ids(client, "&words=secret") == {seen.id, kept.id, unreleased.id}
    async with client_as("viewer") as viewer:
        assert await _ids(viewer, "&words=secret") == {seen.id}
