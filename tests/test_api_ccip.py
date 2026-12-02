"""CCIP/region observability API — coverage overview + per-image detail."""
import pytest

from backend.app.models import ImageRecord, ImageRegion, TagKind
from backend.app.models.tag import image_tag
from backend.app.services.tag_service import TagService
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration


def _ccip(slot: int) -> list[float]:
    v = [0.0] * 768
    v[slot] = 1.0
    return v


async def _figure(db, image_id, ccip):
    db.add(ImageRegion(
        image_record_id=image_id, kind="figure", rx=0.0, ry=0.0, rw=1.0, rh=1.0,
        ccip_embedding=ccip, embedding_version="ccip-test",
    ))


@pytest.mark.asyncio
async def test_overview_reports_coverage(client, db):
    raven = await TagService(db).find_or_create("Raven", TagKind.character)
    ref = await _img(db, "a" * 64)
    await _figure(db, ref.id, _ccip(0))
    await db.execute(image_tag.insert().values(
        image_record_id=ref.id, tag_id=raven.id, source="manual",
    ))
    q = await _img(db, "b" * 64)
    await _figure(db, q.id, _ccip(0))
    await db.commit()

    body = await (await client.get("/api/ccip/overview")).get_json()
    assert body["regions_by_kind"].get("figure", 0) >= 2
    assert body["images_with_figure_ccip"] >= 2
    assert any(
        c["name"] == "Raven" and c["n_refs"] >= 1
        for c in body["character_references"]
    )
    assert "ccip-test" in body["embedding_versions"]


@pytest.mark.asyncio
async def test_overview_counts_only_the_references_matching_uses(client, db):
    """An auto-applied tag is not a reference, so it must not make a character
    look matchable."""
    raven = await TagService(db).find_or_create("Raven", TagKind.character)
    auto = await _img(db, "e" * 64)
    await _figure(db, auto.id, _ccip(0))
    await db.execute(image_tag.insert().values(
        image_record_id=auto.id, tag_id=raven.id, source="ccip_auto",
    ))
    await db.commit()

    body = await (await client.get("/api/ccip/overview")).get_json()
    assert all(c["name"] != "Raven" for c in body["character_references"])
    assert body["auto_applied"] == 1


@pytest.mark.asyncio
async def test_image_detail_shows_regions_and_matches(client, db):
    raven = await TagService(db).find_or_create("Raven", TagKind.character)
    ref = await _img(db, "c" * 64)
    await _figure(db, ref.id, _ccip(0))
    await db.execute(image_tag.insert().values(
        image_record_id=ref.id, tag_id=raven.id, source="manual",
    ))
    q = await _img(db, "d" * 64)
    await _figure(db, q.id, _ccip(0))
    await db.commit()

    body = await (await client.get(f"/api/ccip/images/{q.id}")).get_json()
    assert len(body["regions"]) == 1
    r = body["regions"][0]
    assert r["kind"] == "figure" and r["has_ccip"] is True and r["has_siglip"] is False
    assert any(m["tag_id"] == raven.id for m in body["ccip_matches"])
