"""Variant fold: a picture the artist posted again in another post folds
under one copy in the stacked gallery, and nothing else does. The copy in the
operator's preferred language leads; otherwise the earliest."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    ImageVariant,
    ImportSettings,
    PictureText,
    Post,
)
from backend.app.services.gallery_service import GalleryService
from backend.app.services.variant_fold import (
    Candidate,
    VariantFoldService,
    group_variants,
    language_rank,
    post_languages,
    translation_needs,
)

_BASE = datetime(2026, 6, 1, tzinfo=UTC)
_rng = random.Random(7)


def _hash() -> int:
    return _rng.getrandbits(256)


def _flip(h: int, bits: int) -> int:
    for b in _rng.sample(range(256), bits):
        h ^= 1 << b
    return h


def _c(iid, h, post, days, w=1000, height=1500):
    return Candidate(iid, h, w, height, post, _BASE + timedelta(days=days))


def test_a_repost_in_a_later_post_folds_under_the_first_copy():
    h = _hash()
    out = group_variants([_c(1, h, post=10, days=0), _c(2, _flip(h, 12), post=11, days=30)])
    assert out == {2: 1}


def test_the_earliest_copy_leads_whatever_the_ids():
    h = _hash()
    out = group_variants([_c(5, h, post=10, days=40), _c(9, _flip(h, 4), post=11, days=1)])
    assert out == {5: 9}


def test_copies_chain_back_to_the_first():
    h = _hash()
    mid = _flip(h, 24)
    out = group_variants([
        _c(1, h, post=10, days=0), _c(2, mid, post=11, days=5), _c(3, _flip(mid, 24), post=12, days=9),
    ])
    assert out == {2: 1, 3: 1}


def test_the_copy_in_the_preferred_language_leads_though_posted_later():
    h = _hash()
    japanese = _c(1, h, post=10, days=0)._replace(rank=1)
    english = _c(2, _flip(h, 3), post=11, days=2)._replace(rank=0)
    assert group_variants([japanese, english]) == {1: 2}


def test_copies_in_the_same_or_no_preferred_language_keep_the_earliest_on_top():
    h = _hash()
    first = _c(1, h, post=10, days=0)._replace(rank=1)
    later = _c(2, _flip(h, 3), post=11, days=2)._replace(rank=1)
    assert group_variants([first, later]) == {2: 1}


def test_a_post_takes_the_language_most_of_its_pictures_carry():
    pictures = [
        (10, "en"), (10, "en"), (10, None), (10, "de"),   # one page misread as German
        (11, "ja"), (11, "en"),                            # no majority
        (12, None),
    ]
    assert post_languages(pictures) == {10: "en"}


def test_a_language_ranks_by_its_place_in_the_preferred_list():
    assert language_rank("en", ["en", "ja"]) == 0
    assert language_rank("ja", ["en", "ja"]) == 1
    assert language_rank("de", ["en", "ja"]) == 2
    assert language_rank(None, ["en", "ja"]) == 2
    assert language_rank("en", []) == 0


def test_pictures_of_one_post_do_not_fold():
    h = _hash()
    assert group_variants([_c(1, h, post=10, days=0), _c(2, h, post=10, days=0)]) == {}


def test_a_different_piece_or_a_different_shape_does_not_fold():
    h = _hash()
    assert group_variants([_c(1, h, post=10, days=0), _c(2, _flip(h, 100), post=11, days=3)]) == {}
    assert group_variants([
        _c(1, h, post=10, days=0), _c(2, h, post=11, days=3, w=1500, height=1000),
    ]) == {}


async def _picture(db, artist, post, n, h, days):
    r = ImageRecord(
        path=f"/media/content/fold/{n}.jpg", sha256=f"7{n:063d}", size_bytes=1,
        mime="image/jpeg", width=1000, height=1500, origin="imported_filesystem",
        integrity_status="unknown", primary_post_id=post.id, artist_id=artist.id,
        phash=f"{h:064x}",
    )
    r.effective_date = _BASE + timedelta(days=days)
    r.earliest_post_date = r.effective_date
    db.add(r)
    await db.flush()
    db.add(ImageProvenance(image_record_id=r.id, post_id=post.id))
    return r


async def _seed(db):
    artist = Artist(name="Fold Artist", slug="fold-artist")
    db.add(artist)
    await db.flush()
    posts = []
    for n in range(2):
        p = Post(artist_id=artist.id, external_post_id=f"fold{n}", post_title=f"Fold {n}")
        db.add(p)
        posts.append(p)
    await db.flush()
    h, other = _hash(), _hash()
    first = await _picture(db, artist, posts[0], 1, h, days=0)
    repost = await _picture(db, artist, posts[1], 2, _flip(h, 6), days=60)
    new_piece = await _picture(db, artist, posts[1], 3, other, days=60)
    return artist, posts, first, repost, new_piece


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_fold_records_each_repost_and_the_stacked_gallery_folds_it(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    summary = await VariantFoldService(db).refresh()
    assert summary["written"] >= 1
    rows = (await db.execute(
        ImageVariant.__table__.select().where(ImageVariant.image_id == repost.id)
    )).all()
    assert [(r.image_id, r.lead_id) for r in rows] == [(repost.id, first.id)]

    page = await GalleryService(db).scroll_stacks(cursor=None, limit=10, artist_id=artist.id)
    tiles = {t.id: t for t in page.images}
    assert set(tiles) == {new_piece.id, first.id}
    assert tiles[new_piece.id].stack_ids == (new_piece.id,)
    assert tiles[first.id].stack_ids == (first.id, repost.id)
    assert tiles[first.id].variant_ids == (repost.id,)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_repost_keeps_its_place_when_the_first_copy_is_filtered_out(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    await VariantFoldService(db).refresh()
    page = await GalleryService(db).scroll_stacks(
        cursor=None, limit=10, artist_id=artist.id, date_from=_BASE + timedelta(days=30),
    )
    assert [t.post_id for t in page.images] == [posts[1].id]
    assert set(page.images[0].stack_ids) == {repost.id, new_piece.id}
    assert page.images[0].variant_ids == ()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_refresh_unfolds_a_picture_that_is_no_longer_a_copy(db):
    artist, posts, first, repost, new_piece = await _seed(db)
    svc = VariantFoldService(db)
    await svc.refresh()
    repost.phash = f"{_hash():064x}"
    await db.flush()
    summary = await svc.refresh()
    assert summary["unfolded"] >= 1
    left = (await db.execute(
        ImageVariant.__table__.select().where(ImageVariant.image_id == repost.id)
    )).all()
    assert left == []


async def _translated_pair(db):
    """A two-page comic in Japanese, then the same pages in English a few days
    later. The English second page holds only a sound effect, too little for a
    language of its own."""
    artist = Artist(name="Pair Artist", slug="pair-artist")
    db.add(artist)
    await db.flush()
    ja_post = Post(artist_id=artist.id, external_post_id="pair-ja", post_title="Comic")
    en_post = Post(artist_id=artist.id, external_post_id="pair-en", post_title="Comic, translated")
    db.add_all([ja_post, en_post])
    await db.flush()
    p1, p2 = _hash(), _hash()
    ja1 = await _picture(db, artist, ja_post, 11, p1, days=0)
    ja2 = await _picture(db, artist, ja_post, 12, p2, days=0)
    en1 = await _picture(db, artist, en_post, 13, _flip(p1, 3), days=3)
    en2 = await _picture(db, artist, en_post, 14, _flip(p2, 2), days=3)
    for pic, lang, conf in (
        (ja1, "ja", 0.97), (ja2, "ja", 0.95), (en1, "en", 0.99), (en2, None, None),
    ):
        db.add(PictureText(
            image_record_id=pic.id, reader="ppocr", model="m", text="…",
            language=lang, language_confidence=conf,
        ))
    await db.flush()
    return artist, ja_post, en_post, (ja1, ja2, en1, en2)


async def _prefer(db, languages):
    cfg = (await db.execute(select(ImportSettings).where(ImportSettings.id == 1))).scalar_one()
    cfg.preferred_languages = languages
    await db.flush()


async def _leads(db, ids):
    rows = (await db.execute(
        select(ImageVariant.image_id, ImageVariant.lead_id).where(ImageVariant.image_id.in_(ids))
    )).all()
    return dict(rows)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_a_translated_post_leads_its_stack_in_the_preferred_language(db):
    artist, ja_post, en_post, (ja1, ja2, en1, en2) = await _translated_pair(db)

    # No preference: the Japanese pages, posted first, lead.
    await VariantFoldService(db).refresh()
    assert await _leads(db, [ja1.id, ja2.id, en1.id, en2.id]) == {en1.id: ja1.id, en2.id: ja2.id}

    # English preferred: both English pages lead, the sound-effect page too,
    # because most of its post reads as English.
    await _prefer(db, ["en"])
    await VariantFoldService(db).refresh()
    assert await _leads(db, [ja1.id, ja2.id, en1.id, en2.id]) == {ja1.id: en1.id, ja2.id: en2.id}

    page = await GalleryService(db).scroll_stacks(cursor=None, limit=10, artist_id=artist.id)
    assert [t.post_id for t in page.images] == [en_post.id]
    assert set(page.images[0].variant_ids) == {ja1.id, ja2.id}

    # A language not on the list changes nothing: the earliest leads again.
    await _prefer(db, ["fr"])
    await VariantFoldService(db).refresh()
    assert await _leads(db, [ja1.id, ja2.id, en1.id, en2.id]) == {en1.id: ja1.id, en2.id: ja2.id}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_an_unsure_latin_language_does_not_take_the_lead(db):
    artist, ja_post, en_post, (ja1, ja2, en1, en2) = await _translated_pair(db)
    # The English page's language came back unsure: below the translation
    # floor it is no language, so the earliest copy keeps the lead.
    await db.execute(
        PictureText.__table__.update()
        .where(PictureText.image_record_id == en1.id)
        .values(language_confidence=0.5)
    )
    await _prefer(db, ["en"])
    await VariantFoldService(db).refresh()
    assert (await _leads(db, [en1.id]))[en1.id] == ja1.id

    # Its post's title says English: the poster's word settles the unsure
    # page, and it leads.
    en_post.post_title = "Comic [English]"
    await db.flush()
    await VariantFoldService(db).refresh()
    assert (await _leads(db, [ja1.id]))[ja1.id] == en1.id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_translation_services_reading_names_a_pages_language_once_it_has_one(db):
    _artist, _ja, _en, (ja1, _ja2, en1, _en2) = await _translated_pair(db)
    # The GPU agent's reading of the English page was named Chinese, so the
    # Japanese page, posted first, leads.
    await db.execute(
        PictureText.__table__.update()
        .where(PictureText.image_record_id == en1.id)
        .values(language="zh")
    )
    await _prefer(db, ["en"])
    await VariantFoldService(db).refresh()
    assert (await _leads(db, [en1.id]))[en1.id] == ja1.id

    # The service could not read the page: the agent's reading still counts.
    service = PictureText(
        image_record_id=en1.id, reader="interpreter", model="not read", text="",
        error="HTTP 400: not a picture",
    )
    db.add(service)
    await db.flush()
    await VariantFoldService(db).refresh()
    assert (await _leads(db, [en1.id]))[en1.id] == ja1.id

    # It read the page and named it English: its reading is the one used.
    service.error, service.model, service.text = None, "m", "…"
    service.language, service.language_confidence = "en", 0.98
    await db.flush()
    await VariantFoldService(db).refresh()
    assert (await _leads(db, [ja1.id]))[ja1.id] == en1.id


def test_a_page_needs_a_translation_only_when_no_copy_is_in_a_language_you_read():
    # Pages: (image id, post id, named language, trusted language).
    pages = [
        (1, 10, "ja", "ja"),   # Japanese; its copy 2 is English → covered
        (2, 20, "en", "en"),
        (3, 30, "ja", "ja"),   # Japanese, copies 3 and 4 both Japanese → one translation
        (4, 40, "ja", "ja"),
        (5, 50, "zh", "zh"),   # Chinese, no copy → one translation
        (6, 60, "sw", None),   # named, but too unsure to trust → undecided
        (7, 70, "en", "en"),   # English, no copy → covered
    ]
    leads = {2: 1, 4: 3}
    needs = translation_needs(pages, leads, ["en"])
    assert needs["needed"] == 2
    assert needs["needed_by_language"] == [
        {"language": "ja", "pages": 1}, {"language": "zh", "pages": 1},
    ]
    assert needs["covered"] == 3
    assert needs["unsure"] == 1


def test_a_post_in_your_language_covers_its_pages_with_too_few_words_to_trust():
    # Post 10's other pages are English, so page 3 (unsure on its own) reads
    # as English with them; postless pages keep their own language.
    pages = [
        (1, 10, "en", "en"), (2, 10, "en", "en"), (3, 10, "sw", None),
        (4, None, "ja", "ja"), (5, None, "ja", "ja"),
    ]
    needs = translation_needs(pages, {}, ["en"])
    assert needs["covered"] == 3
    assert needs["unsure"] == 0
    assert needs["needed"] == 2


def test_a_page_too_unsure_to_trust_takes_its_post_titles_language():
    # Post 20's title says English; its only page has too few words to tell.
    # Post 30 says nothing, so its unsure page stays undecided.
    pages = [(1, 20, "sw", None), (2, 30, "tl", None), (3, 40, "ja", "ja")]
    needs = translation_needs(pages, {}, ["en"], {20: "en", 40: "en"})
    assert needs["from_title"] == 1
    assert needs["covered"] == 1
    assert needs["unsure"] == 1
    # A trusted answer outranks the title: page 3 is still Japanese.
    assert needs["needed_by_language"] == [{"language": "ja", "pages": 1}]
