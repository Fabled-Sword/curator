"""Related tags (GalleryService.related_tags, GET /api/gallery/related-tags):
the tags that turn up in a filter's results far more often than in the library,
ranked by rank_related, leaving out the tags the filter already names."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.models import ImageRecord, Tag, TagKind
from backend.app.models.tag import image_tag
from backend.app.services.gallery_service import GalleryService, rank_related


def test_a_tag_common_everywhere_scores_nothing():
    # 'wip' is on half the results and half the library: no lift.
    ranked = rank_related({1: 50, 2: 40}, {1: 5000, 2: 400}, counted=100, library_total=10_000)
    assert [t for t, _ in ranked] == [2]


def test_count_weighs_against_a_rare_one_off():
    # Tag 3 is seen once (left out); tag 4 is seen often and is more distinctive
    # overall than tag 5, which is rarer in the library but seen only twice.
    ranked = rank_related(
        {3: 1, 4: 60, 5: 2}, {3: 1, 4: 600, 5: 2}, counted=100, library_total=10_000,
    )
    assert [t for t, _ in ranked] == [4, 5]


def test_nothing_to_rank_without_results_or_library():
    assert rank_related({1: 5}, {1: 5}, counted=0, library_total=0) == []


async def _img(db, n, tags):
    rec = ImageRecord(
        path=f"/media/content/related/{n}.jpg", sha256=f"r{n:063d}",
        size_bytes=1, mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC) - timedelta(minutes=n)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    for tag in tags:
        await db.execute(image_tag.insert().values(
            image_record_id=rec.id, tag_id=tag.id, source="manual"))
    return rec


async def _tags(db, *names):
    out = []
    for name in names:
        tag = Tag(name=name, kind=TagKind.general)
        db.add(tag)
        out.append(tag)
    await db.flush()
    return out


async def _library(db):
    """20 pictures. 'rain' is on 5 of them, and 4 of those also carry
    'umbrella', which is on no other picture. 'common' is on every picture."""
    rain, umbrella, common = await _tags(db, "rain", "umbrella", "common")
    for n in range(20):
        tags = [common]
        if n < 5:
            tags.append(rain)
        if n < 4:
            tags.append(umbrella)
        await _img(db, n, tags)
    return rain, umbrella, common


@pytest.mark.integration
@pytest.mark.asyncio
async def test_related_tags_rank_what_stands_out_in_the_results(db):
    rain, umbrella, _common = await _library(db)
    rel = await GalleryService(db).related_tags(tag_ids=[rain.id])
    assert [(t.name, t.count) for t in rel.tags] == [("umbrella", 4)]
    assert rel.counted == 5 and rel.sampled is False


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_filter_s_own_tags_are_left_out(db):
    rain, umbrella, _common = await _library(db)
    rel = await GalleryService(db).related_tags(tag_ids=[rain.id, umbrella.id])
    assert rel.tags == []


@pytest.mark.integration
@pytest.mark.asyncio
async def test_related_tags_route(client, db):
    rain, umbrella, _common = await _library(db)
    await db.commit()
    resp = await client.get(f"/api/gallery/related-tags?tag_id={rain.id}")
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body["tags"] == [
        {"id": umbrella.id, "name": "umbrella", "kind": "general", "count": 4},
    ]
    assert body["counted"] == 5 and body["sampled"] is False
    assert (await client.get("/api/gallery/related-tags?tag_id=x")).status_code == 400
