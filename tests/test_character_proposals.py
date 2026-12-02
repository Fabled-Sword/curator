"""Unnamed characters: a group is reviewed one batch at a time, naming tags
only the pictures of the batch the operator kept, an unticked picture leaves
the group for good, and the tagger's name guesses are offered as the
operator's own tags where they match one."""

import pytest
from sqlalchemy import select

from backend.app.models import (
    CharacterProposal,
    CharacterProposalExclusion,
    ImageRegion,
    Tag,
    TagKind,
)
from backend.app.models.tag import image_tag
from backend.app.services.character_proposal_service import BATCH, fold, series_hint
from tests.factories import make_image_async as _img

integration = pytest.mark.integration


def test_spellings_of_one_name_fold_together():
    assert fold("uraraka_ochako") == fold("Uraraka Ochako")
    assert fold("ochako_uraraka") == fold("Uraraka Ochako")
    assert fold("jirou_kyouka") == fold("Jiro Kyoka")
    assert fold("power_(chainsaw_man)") == fold("Power")
    assert fold("Velma Dinkley") != fold("amamiya_ren")


def test_a_trailing_qualifier_is_the_series_hint():
    assert series_hint("power_(chainsaw_man)") == "Chainsaw Man"
    assert series_hint("nicole_watterson") is None


async def _group(db, n: int, *, tag: str = "cp") -> CharacterProposal:
    ids, regions = [], []
    for i in range(n):
        img = await _img(db, f"{tag}{i:04d}".ljust(64, "0"), width=400, height=800)
        reg = ImageRegion(
            image_record_id=img.id, kind="figure", rx=0.25, ry=0.1, rw=0.5, rh=0.6,
            ccip_embedding=[0.1] * 768, embedding_version="ccip-test",
        )
        db.add(reg)
        await db.flush()
        ids.append(img.id)
        regions.append(reg.id)
    prop = CharacterProposal(
        image_ids=ids, region_ids=regions, n_pictures=n, n_artists=1, cohesion=0.9,
    )
    db.add(prop)
    await db.flush()
    return prop


async def _tagged(db, tag_id: int) -> dict[int, str]:
    rows = await db.execute(
        select(image_tag.c.image_record_id, image_tag.c.source)
        .where(image_tag.c.tag_id == tag_id)
    )
    return dict(rows.all())


@pytest.fixture
def no_refresh(monkeypatch):
    monkeypatch.setattr(
        "backend.app.tasks.ml.refresh_character_prototypes.delay", lambda *a, **k: None,
    )


@integration
@pytest.mark.asyncio
async def test_naming_tags_only_the_kept_batch_and_the_group_comes_back_named(
    client, db, no_refresh,
):
    prop = await _group(db, BATCH + 5)
    ids = list(prop.image_ids)
    await db.commit()

    body = await (await client.get("/api/characters/proposals")).get_json()
    assert body["total"] == 1 and body["batch_size"] == BATCH
    [card] = body["proposals"]
    assert card["remaining"] == BATCH + 5 and card["named"] is None
    batch = [p["image_id"] for p in card["batch"]]
    assert batch == ids[:BATCH]
    assert card["batch"][0]["crop"] == {"x": 0.25, "y": 0.1, "w": 0.5, "h": 0.6}

    kept, out = batch[:-1], batch[-1]
    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "name": "nova starling", "image_ids": kept, "left_out": [out],
    })
    assert resp.status_code == 200
    named = await resp.get_json()
    assert named["tagged"] == BATCH - 1 and named["left_out"] == 1
    assert named["remaining"] == 5 and named["status"] == "pending"
    assert named["tag"]["name"] == "Nova Starling"

    tagged = await _tagged(db, named["tag"]["id"])
    assert sorted(tagged) == sorted(kept)
    assert set(tagged.values()) == {"ml_accepted"}
    excluded = (await db.execute(
        select(CharacterProposalExclusion.image_record_id)
        .where(CharacterProposalExclusion.proposal_id == prop.id)
    )).scalars().all()
    assert excluded == [out]

    body = await (await client.get("/api/characters/proposals")).get_json()
    [card] = body["proposals"]
    assert card["named"]["name"] == "Nova Starling"
    rest = [p["image_id"] for p in card["batch"]]
    assert rest == ids[BATCH:]
    one = await (await client.get(f"/api/characters/proposals/{prop.id}")).get_json()
    assert one == card

    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "tag_id": named["tag"]["id"], "image_ids": rest, "left_out": [],
    })
    assert (await resp.get_json())["status"] == "named"
    body = await (await client.get("/api/characters/proposals")).get_json()
    assert body["proposals"] == [] and body["total"] == 0
    assert (await client.get(f"/api/characters/proposals/{prop.id}")).status_code == 404


@integration
@pytest.mark.asyncio
async def test_more_than_a_batch_or_pictures_outside_the_group_are_not_tagged(
    client, db, no_refresh,
):
    prop = await _group(db, BATCH + 2, tag="cq")
    outsider = await _img(db, "cq-outsider".ljust(64, "0"))
    await db.commit()

    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "name": "Wren", "image_ids": prop.image_ids[:BATCH + 1], "left_out": [],
    })
    assert resp.status_code == 400
    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "name": "Wren", "image_ids": [outsider.id], "left_out": [],
    })
    assert resp.status_code == 400

    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "name": "Wren", "image_ids": [prop.image_ids[0], outsider.id], "left_out": [],
    })
    out = await resp.get_json()
    assert out["tagged"] == 1
    assert list(await _tagged(db, out["tag"]["id"])) == [prop.image_ids[0]]


@integration
@pytest.mark.asyncio
async def test_a_matcher_tag_on_a_kept_picture_becomes_the_operators(client, db, no_refresh):
    prop = await _group(db, 5, tag="cr")
    tag = Tag(name="Juniper", kind=TagKind.character)
    db.add(tag)
    await db.flush()
    await db.execute(image_tag.insert().values(
        image_record_id=prop.image_ids[0], tag_id=tag.id, source="ccip_auto",
    ))
    await db.execute(image_tag.insert().values(
        image_record_id=prop.image_ids[1], tag_id=tag.id, source="manual",
    ))
    await db.commit()

    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "tag_id": tag.id, "image_ids": prop.image_ids, "left_out": [],
    })
    assert resp.status_code == 200
    tagged = await _tagged(db, tag.id)
    assert tagged[prop.image_ids[0]] == "ml_accepted"
    assert tagged[prop.image_ids[1]] == "manual"


@integration
@pytest.mark.asyncio
async def test_a_dismissed_group_is_closed(client, db, no_refresh):
    prop = await _group(db, 5, tag="cs")
    await db.commit()

    resp = await client.post(f"/api/characters/proposals/{prop.id}/dismiss")
    assert resp.status_code == 200
    body = await (await client.get("/api/characters/proposals")).get_json()
    assert body["proposals"] == []
    resp = await client.post(f"/api/characters/proposals/{prop.id}/name", json={
        "name": "Late", "image_ids": prop.image_ids, "left_out": [],
    })
    assert resp.status_code == 400
    assert (await client.post("/api/characters/proposals/999999/dismiss")).status_code == 404


@integration
@pytest.mark.asyncio
async def test_a_tagger_guess_is_offered_as_the_operators_tag_where_one_matches(client, db):
    tag = Tag(name="Uraraka Ochako", kind=TagKind.character)
    db.add(tag)
    prop = await _group(db, 5, tag="ct")
    prop.name_votes = [
        {"name": "ochako_uraraka", "pictures": 4},
        {"name": "power_(chainsaw_man)", "pictures": 1},
    ]
    await db.commit()

    [card] = (await (await client.get("/api/characters/proposals")).get_json())["proposals"]
    first, second = card["name_votes"]
    assert first["tag"]["id"] == tag.id and first["pictures"] == 4
    assert second["tag"] is None
    assert (second["name"], second["series_hint"]) == ("Power", "Chainsaw Man")


async def _guessed_group(db, tag: str):
    known = Tag(name="Uraraka Ochako", kind=TagKind.character)
    db.add(known)
    prop = await _group(db, 4, tag=tag)
    prop.name_votes = [
        {"name": "ochako_uraraka", "pictures": 3},
        {"name": "power_(chainsaw_man)", "pictures": 1},
    ]
    await db.commit()
    return prop, known


async def _from_groups(client, image_id: int) -> list[dict]:
    body = await (await client.get(f"/api/images/{image_id}/suggestions?min=0")).get_json()
    return body["from_groups"]


@integration
@pytest.mark.asyncio
async def test_the_viewer_offers_a_groups_name_guesses_for_its_pictures(client, db):
    prop, known = await _guessed_group(db, "cv")

    rows = await _from_groups(client, prop.image_ids[0])
    by_name = {r["display_name"]: r for r in rows}
    assert by_name["Uraraka Ochako"]["canonical_tag_id"] == known.id
    assert by_name["Power"]["canonical_tag_id"] is None
    assert {r["category"] for r in rows} == {"character"}
    assert {r["group_id"] for r in rows} == {prop.id}
    assert all(r["sources"] == ["group"] for r in rows)


@integration
@pytest.mark.asyncio
async def test_accepting_a_group_guess_in_the_viewer_tags_only_that_picture(client, db):
    prop, known = await _guessed_group(db, "cw")
    first, *rest = prop.image_ids

    resp = await client.post(
        f"/api/images/{first}/suggestions/accept", json={"tag_id": known.id},
    )
    assert resp.status_code == 200
    assert set(await _tagged(db, known.id)) == {first}
    # The group stays open for its other pictures, which still get the guess.
    assert (await db.get(CharacterProposal, prop.id)).status == "pending"
    assert "Uraraka Ochako" in {r["display_name"] for r in await _from_groups(client, rest[0])}
    # The accepted picture no longer gets the name it now has.
    assert "Uraraka Ochako" not in {r["display_name"] for r in await _from_groups(client, first)}


@integration
@pytest.mark.asyncio
async def test_no_guesses_for_a_picture_taken_out_or_a_dismissed_group(client, db, no_refresh):
    prop, _ = await _guessed_group(db, "cx")
    first, second = prop.image_ids[:2]
    db.add(CharacterProposalExclusion(proposal_id=prop.id, image_record_id=first))
    await db.commit()
    assert await _from_groups(client, first) == []

    assert (await client.post(f"/api/characters/proposals/{prop.id}/dismiss")).status_code == 200
    assert await _from_groups(client, second) == []


@integration
@pytest.mark.asyncio
async def test_a_group_already_named_offers_its_name(client, db):
    prop, _ = await _guessed_group(db, "cy")
    named = Tag(name="Wren", kind=TagKind.character)
    db.add(named)
    await db.flush()
    prop.tag_id = named.id
    await db.commit()

    rows = await _from_groups(client, prop.image_ids[0])
    assert [(r["display_name"], r["canonical_tag_id"]) for r in rows] == [("Wren", named.id)]
