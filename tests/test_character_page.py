"""A character's page: its references cropped to the region each came from,
the artists who draw it, its fandom, counts split by who tagged, and "Not
this character", which untags a reference, records the rejection and drops
it from the page."""

import pytest
from sqlalchemy import insert, select

from backend.app.models import (
    Artist,
    CharacterPrototype,
    ImageRecord,
    ImageRegion,
    TagKind,
    TagSuggestionRejection,
)
from backend.app.models.tag import image_tag
from backend.app.services.tag_service import TagService

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _no_refresh(monkeypatch):
    """The reference refresh runs on a worker; here it is only asked for."""
    asked = []
    monkeypatch.setattr(
        "backend.app.tasks.ml.refresh_character_prototypes.delay",
        lambda *a, **k: asked.append(True),
    )
    return asked


async def _picture(db, n, artist=None):
    rec = ImageRecord(
        path=f"/media/content/char{n}.jpg", sha256=f"{n + 4000:064d}", size_bytes=1,
        mime="image/jpeg", width=400, height=800, origin="uploaded",
        artist_id=artist.id if artist else None,
    )
    db.add(rec)
    await db.flush()
    return rec


async def _tag(db, image, tag, source="manual"):
    await db.execute(insert(image_tag).values(
        image_record_id=image.id, tag_id=tag.id, source=source,
    ))


async def _reference(db, image, tag, kind="figure"):
    region = ImageRegion(
        image_record_id=image.id, kind=kind, rx=0.25, ry=0.1, rw=0.5, rh=0.6,
    )
    db.add(region)
    await db.flush()
    proto = CharacterPrototype(
        tag_id=tag.id, kind=kind, region_id=region.id, ccip_embedding=[0.0] * 768,
    )
    db.add(proto)
    await db.flush()
    return proto


async def _alice(db):
    """Alice of Wonderland: two artists, three pictures by people, one by the
    matcher, and references on two of the people-tagged pictures."""
    tags = TagService(db)
    wonderland = await tags.find_or_create("Wonderland", TagKind.fandom)
    alice = await tags.find_or_create("Alice", TagKind.character, fandom_id=wonderland.id)
    mira = Artist(name="Mira", slug="mira")
    jun = Artist(name="Jun", slug="jun")
    db.add_all([mira, jun])
    await db.flush()
    pics = [
        await _picture(db, 1, mira), await _picture(db, 2, mira),
        await _picture(db, 3, jun), await _picture(db, 4, mira),
    ]
    for pic in pics[:3]:
        await _tag(db, pic, alice)
    await _tag(db, pics[3], alice, source="ccip_auto")
    await _reference(db, pics[0], alice)
    await _reference(db, pics[2], alice, kind="head")
    await db.commit()
    return alice, wonderland, pics


@pytest.mark.asyncio
async def test_the_page_shows_references_artists_fandom_and_counts(client, db):
    alice, wonderland, pics = await _alice(db)
    resp = await client.get(f"/api/characters/{alice.id}")
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body["name"] == "Alice"
    assert body["fandom"] == {"id": wonderland.id, "name": "Wonderland"}
    assert body["counts"] == {"total": 4, "by_people": 3, "by_matcher": 1}
    assert [(a["name"], a["count"]) for a in body["artists"]] == [("Mira", 3), ("Jun", 1)]
    assert body["more_artists"] == 0
    refs = {r["image_id"]: r for r in body["references"]}
    assert set(refs) == {pics[0].id, pics[2].id}
    assert refs[pics[0].id]["crop"] == {"x": 0.25, "y": 0.1, "w": 0.5, "h": 0.6}
    assert refs[pics[2].id]["kind"] == "head"


@pytest.mark.asyncio
async def test_only_a_character_tag_has_a_page(client, db):
    general = await TagService(db).find_or_create("Sky", TagKind.general)
    await db.commit()
    assert (await client.get(f"/api/characters/{general.id}")).status_code == 404
    assert (await client.get("/api/characters/999999")).status_code == 404


@pytest.mark.asyncio
async def test_a_viewer_does_not_see_a_character_on_none_of_its_pictures(client_as, db):
    alice, _, _ = await _alice(db)
    async with client_as("viewer") as viewer:
        assert (await viewer.get(f"/api/characters/{alice.id}")).status_code == 404


@pytest.mark.asyncio
async def test_not_this_character_untags_and_drops_the_reference(client, db, _no_refresh):
    alice, _, pics = await _alice(db)
    resp = await client.post(f"/api/characters/{alice.id}/not-this/{pics[0].id}")
    assert resp.status_code == 200
    assert _no_refresh == [True]

    body = await (await client.get(f"/api/characters/{alice.id}")).get_json()
    assert [r["image_id"] for r in body["references"]] == [pics[2].id]
    assert body["counts"]["total"] == 3
    rejected = (await db.execute(
        select(TagSuggestionRejection.image_record_id)
        .where(TagSuggestionRejection.tag_id == alice.id)
    )).scalars().all()
    assert rejected == [pics[0].id]


@pytest.mark.asyncio
async def test_not_this_character_on_a_picture_without_it_is_refused(client, db):
    alice, _, _ = await _alice(db)
    other = await _picture(db, 9)
    await db.commit()
    resp = await client.post(f"/api/characters/{alice.id}/not-this/{other.id}")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_not_this_character_needs_the_tagging_capability(client_as, db):
    alice, _, pics = await _alice(db)
    async with client_as("viewer") as viewer:
        resp = await viewer.post(f"/api/characters/{alice.id}/not-this/{pics[0].id}")
        assert resp.status_code == 403
