"""Sidecar tags in a picture's Suggestions rail: the post's own tags
and a Hydrus export's tags, each behind its ML-settings switch, matched to
existing tags (by name or alias) or offered as new ones that accepting
creates. Nothing is applied until accepted."""

import pytest
from sqlalchemy import func, select

from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    Post,
    Source,
    Tag,
    TagAlias,
    TagKind,
    sidecar_tag,
)
from backend.app.models.tag import image_tag
from backend.app.services.tag_service import TagService

pytestmark = pytest.mark.integration


async def _picture(db, n=1):
    img = ImageRecord(
        path=f"/media/content/side{n}.jpg", sha256=f"{n:064d}", size_bytes=1,
        mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    db.add(img)
    await db.flush()
    return img


async def _with_post_tags(db, img, tags):
    a = Artist(name="Someone", slug="someone")
    db.add(a)
    await db.flush()
    s = Source(artist_id=a.id, platform="patreon", url="https://patreon.test/someone")
    db.add(s)
    await db.flush()
    p = Post(source_id=s.id, artist_id=a.id, external_post_id="1")
    db.add(p)
    await db.flush()
    db.add(ImageProvenance(
        image_record_id=img.id, post_id=p.id, source_id=s.id,
        captured_metadata={"category": "patreon", "tags": tags},
    ))
    await db.flush()


async def _switch(client, **on):
    resp = await client.patch("/api/ml/settings", json=on)
    assert resp.status_code == 200


async def _sidecars(client, img):
    resp = await client.get(f"/api/images/{img.id}/suggestions")
    assert resp.status_code == 200
    return {s["display_name"]: s for s in (await resp.get_json())["from_sidecars"]}


@pytest.mark.asyncio
async def test_nothing_is_offered_while_the_switches_are_off(client, db):
    img = await _picture(db)
    await _with_post_tags(db, img, ["2026", "CG"])
    await db.commit()
    assert await _sidecars(client, img) == {}


@pytest.mark.asyncio
async def test_post_tags_match_existing_tags_or_are_offered_as_new(client, db):
    img = await _picture(db)
    alice = await TagService(db).find_or_create("Alice", TagKind.character)
    await _with_post_tags(db, img, ["2026", "alice", "character:bob", "creator:someone"])
    await db.commit()
    await _switch(client, sidecar_post_tags_enabled=True)

    found = await _sidecars(client, img)
    assert set(found) == {"Alice", "2026", "Bob"}
    assert found["Alice"]["canonical_tag_id"] == alice.id
    assert found["Alice"]["category"] == "character"
    assert found["2026"]["canonical_tag_id"] is None
    assert found["2026"]["category"] == "general"
    assert found["Bob"]["category"] == "character"
    assert found["2026"]["sources"] == ["post"]
    applied = (await db.execute(
        select(func.count()).select_from(image_tag)
        .where(image_tag.c.image_record_id == img.id)
    )).scalar()
    assert applied == 0


@pytest.mark.asyncio
async def test_accepting_a_new_tag_creates_and_applies_it(client, db):
    img = await _picture(db)
    await _with_post_tags(db, img, ["monthly picture"])
    await db.commit()
    await _switch(client, sidecar_post_tags_enabled=True)

    resp = await client.post(
        f"/api/images/{img.id}/suggestions/accept",
        json={"name": "monthly picture", "kind": "general"},
    )
    assert resp.status_code == 200
    tag_id = (await resp.get_json())["tag_id"]
    tag = await db.get(Tag, tag_id)
    assert tag.name == "Monthly Picture"
    assert tag.kind == TagKind.general
    assert await _sidecars(client, img) == {}

    bad = await client.post(
        f"/api/images/{img.id}/suggestions/accept", json={"name": "x", "kind": "artist"},
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_hydrus_tags_match_by_alias_and_skip_the_creator(client, db):
    img = await _picture(db)
    cat = await TagService(db).find_or_create("Cat", TagKind.general)
    db.add(TagAlias(alias_string="kitty", alias_category="general", canonical_tag_id=cat.id))
    for name in ("kitty", "series:wonderland", "creator:bob"):
        await db.execute(sidecar_tag.insert().values(
            image_record_id=img.id, source="hydrus", name=name,
        ))
    await db.commit()
    await _switch(client, sidecar_hydrus_tags_enabled=True)

    found = await _sidecars(client, img)
    assert set(found) == {"Cat", "Wonderland"}
    assert found["Cat"]["canonical_tag_id"] == cat.id
    assert found["Wonderland"]["category"] == "fandom"
    assert found["Wonderland"]["sources"] == ["hydrus"]


@pytest.mark.asyncio
async def test_a_new_tag_is_dismissed_and_restored_by_its_key(client, db):
    img = await _picture(db)
    await _with_post_tags(db, img, ["June"])
    await db.commit()
    await _switch(client, sidecar_post_tags_enabled=True)

    key = (await _sidecars(client, img))["June"]["key"]
    assert key == "general:june"
    resp = await client.post(f"/api/images/{img.id}/suggestions/dismiss", json={"key": key})
    assert resp.status_code == 204
    assert (await _sidecars(client, img))["June"]["rejected"] is True
    resp = await client.post(f"/api/images/{img.id}/suggestions/undismiss", json={"key": key})
    assert resp.status_code == 204
    assert (await _sidecars(client, img))["June"]["rejected"] is False


@pytest.mark.asyncio
async def test_the_switches_take_only_true_or_false(client):
    resp = await client.patch("/api/ml/settings", json={"sidecar_post_tags_enabled": "yes"})
    assert resp.status_code == 400
    body = await (await client.get("/api/ml/settings")).get_json()
    assert body["sidecar_post_tags_enabled"] is False
    assert body["sidecar_hydrus_tags_enabled"] is False
