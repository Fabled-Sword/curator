"""Series that set themselves up: a scan proposes them from post titles,
accepting one makes the series, and new posts with the same name join it."""

import pytest
from sqlalchemy import select

from backend.app.models import Artist, ImageRecord, Post, SeriesChapter
from backend.app.models.series_page import SeriesPage
from backend.app.models.series_proposal import SeriesProposal
from backend.app.models.series_suggestion import SeriesSuggestion
from backend.app.services.series_proposal_service import SeriesProposalService
from backend.app.services.series_service import SeriesError, SeriesService

pytestmark = pytest.mark.integration

_SEQ = 0


async def _artist(db, name):
    a = Artist(name=name, slug=name.lower().replace(" ", "-"))
    db.add(a)
    await db.flush()
    return a


async def _post(db, artist, title, n=2):
    global _SEQ
    _SEQ += 1
    p = Post(artist_id=artist.id, external_post_id=f"sp{_SEQ}", post_title=title)
    db.add(p)
    await db.flush()
    for _ in range(n):
        _SEQ += 1
        db.add(ImageRecord(
            path=f"/tmp/fc_sp_{_SEQ}.png", sha256=f"{_SEQ:064x}",
            size_bytes=1, mime="image/png", origin="downloaded",
            primary_post_id=p.id, artist_id=artist.id,
        ))
    await db.flush()
    return p


async def _pages(db, series_tag_id):
    rows = (await db.execute(
        select(ImageRecord.primary_post_id)
        .join(SeriesPage, SeriesPage.image_id == ImageRecord.id)
        .where(SeriesPage.series_tag_id == series_tag_id)
        .order_by(SeriesPage.page_number, SeriesPage.id)
    )).scalars().all()
    return list(dict.fromkeys(rows))


@pytest.mark.asyncio
async def test_a_scan_proposes_a_series_from_numbered_posts(db):
    a = await _artist(db, "Proposal Artist")
    p2 = await _post(db, a, "Lighthouse #2")
    p1 = await _post(db, a, "Lighthouse #1", n=3)
    await _post(db, a, "A pinup")

    svc = SeriesProposalService(db)
    assert (await svc.scan())["proposed"] == 1
    [prop] = await svc.list_pending()
    assert prop["name"] == "Lighthouse"
    assert prop["artist_name"] == "Proposal Artist"
    assert [p["post_id"] for p in prop["posts"]] == [p1.id, p2.id]
    assert [p["number"] for p in prop["posts"]] == [1, 2]
    assert prop["image_count"] == 5
    assert all(p["thumbnail_url"] for p in prop["posts"])

    # A second scan changes nothing.
    again = await svc.scan()
    assert again["proposed"] == again["refreshed"] == again["removed"] == 0


@pytest.mark.asyncio
async def test_accepting_makes_the_series_in_reading_order(db):
    a = await _artist(db, "Comic Artist")
    c2 = await _post(db, a, "Comic Ch2 P1")
    c1b = await _post(db, a, "Comic Ch1 P2")
    c1a = await _post(db, a, "Comic Ch1 P1")

    svc = SeriesProposalService(db)
    await svc.scan()
    [prop] = await svc.list_pending()
    out = await svc.accept(prop["id"], name="My Comic")
    assert out["name"] == "My Comic"
    assert out["pages"] == 6 and out["posts"] == 3
    assert await _pages(db, out["series_tag_id"]) == [c1a.id, c1b.id, c2.id]

    parts = (await db.execute(
        select(SeriesChapter.stated_part)
        .where(SeriesChapter.series_tag_id == out["series_tag_id"])
        .order_by(SeriesChapter.stated_part)
    )).scalars().all()
    assert parts == [1, 2]
    assert await svc.list_pending() == []


@pytest.mark.asyncio
async def test_accept_takes_the_operators_choice_and_order_of_posts(db):
    a = await _artist(db, "Choosy Artist")
    p1 = await _post(db, a, "Story part 1")
    p2 = await _post(db, a, "Story part 2")
    p3 = await _post(db, a, "Story part 3")

    svc = SeriesProposalService(db)
    await svc.scan()
    [prop] = await svc.list_pending()
    out = await svc.accept(prop["id"], post_ids=[p3.id, p1.id, 999_999])
    assert await _pages(db, out["series_tag_id"]) == [p3.id, p1.id]

    # The post left out is neither proposed again nor added on the next scan.
    assert (await svc.scan())["joined"] == 0
    assert await svc.list_pending() == []
    assert p2.id not in await _pages(db, out["series_tag_id"])
    assert (await db.get(SeriesProposal, prop["id"])).status == "accepted"

    with pytest.raises(SeriesError):
        await svc.accept(prop["id"])


@pytest.mark.asyncio
async def test_a_new_post_joins_its_accepted_series(db):
    a = await _artist(db, "Ongoing Artist")
    await _post(db, a, "Saga #1")
    await _post(db, a, "Saga #2")
    svc = SeriesProposalService(db)
    await svc.scan()
    [prop] = await svc.list_pending()
    out = await svc.accept(prop["id"])
    sid = out["series_tag_id"]

    p3 = await _post(db, a, "Saga #3")
    assert (await svc.scan())["joined"] == 1
    assert (await _pages(db, sid))[-1] == p3.id

    # A post the operator takes out of the series is not put back.
    imgs = (await db.execute(
        select(ImageRecord.id).where(ImageRecord.primary_post_id == p3.id)
    )).scalars().all()
    await SeriesService(db).remove_images(sid, list(imgs))
    assert (await svc.scan())["joined"] == 0
    assert p3.id not in await _pages(db, sid)


@pytest.mark.asyncio
async def test_with_auto_join_off_a_new_post_waits_in_the_suggestion_queue(db):
    a = await _artist(db, "Careful Artist")
    await _post(db, a, "Tale #1")
    await _post(db, a, "Tale #2")
    svc = SeriesProposalService(db)
    await svc.scan()
    [prop] = await svc.list_pending()
    sid = (await svc.accept(prop["id"]))["series_tag_id"]

    p3 = await _post(db, a, "Tale #3")
    assert (await svc.scan(autojoin=False))["queued"] == 1
    assert p3.id not in await _pages(db, sid)
    sug = (await db.execute(
        select(SeriesSuggestion).where(SeriesSuggestion.post_id == p3.id)
    )).scalar_one()
    assert sug.series_tag_id == sid and sug.status == "pending"


@pytest.mark.asyncio
async def test_a_dismissed_proposal_is_not_proposed_again(db):
    a = await _artist(db, "Noisy Artist")
    await _post(db, a, "Sketch #1")
    await _post(db, a, "Sketch #2")
    svc = SeriesProposalService(db)
    await svc.scan()
    [prop] = await svc.list_pending()
    await svc.dismiss(prop["id"])
    await _post(db, a, "Sketch #3")
    await svc.scan()
    assert await svc.list_pending() == []


@pytest.mark.asyncio
async def test_posts_already_in_a_series_are_left_alone(db):
    a = await _artist(db, "Settled Artist")
    p1 = await _post(db, a, "Arc #1")
    await _post(db, a, "Arc #2")
    await SeriesService(db).promote_post_to_series(p1.id)

    svc = SeriesProposalService(db)
    await svc.scan()
    assert await svc.list_pending() == []


@pytest.mark.asyncio
async def test_two_artists_with_one_series_name_get_two_series(db):
    a = await _artist(db, "First Artist")
    b = await _artist(db, "Second Artist")
    for artist in (a, b):
        await _post(db, artist, "Sketchbook #1")
        await _post(db, artist, "Sketchbook #2")
    svc = SeriesProposalService(db)
    await svc.scan()
    props = await svc.list_pending()
    assert len(props) == 2
    names = {(await svc.accept(p["id"]))["name"] for p in props}
    assert len(names) == 2
    assert "Sketchbook" in names


@pytest.mark.asyncio
async def test_dismissing_an_artist_dismisses_all_its_proposals(db):
    a = await _artist(db, "Busy Artist")
    for stem in ("Alpha", "Beta"):
        await _post(db, a, f"{stem} #1")
        await _post(db, a, f"{stem} #2")
    svc = SeriesProposalService(db)
    await svc.scan()
    assert len(await svc.list_pending(a.id)) == 2
    assert await svc.dismiss_artist(a.id) == 2
    assert await svc.list_pending(a.id) == []
