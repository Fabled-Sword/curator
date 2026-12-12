"""Finding pictures by the words read in them: the gallery's `words` filter
keeps the pictures whose read text holds every word, in any case, as part of
a longer word too, so a word in a language written without spaces is found.
It composes with the other filters and counts like them in a saved search."""
import pytest

from backend.app.models import PictureText
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration


async def _page(db, sha: str, *texts: str):
    pic = await _img(db, sha * 32)
    for reader, text in zip(("ppocr", "manga-ocr"), texts, strict=False):
        db.add(PictureText(image_record_id=pic.id, reader=reader, model="m", text=text))
    await db.flush()
    return pic


async def _found(client, words: str, **extra) -> set[int]:
    resp = await client.get(
        "/api/gallery/scroll", query_string={"limit": 100, "words": words, **extra},
    )
    assert resp.status_code == 200
    return {i["id"] for i in (await resp.get_json())["images"]}


@pytest.mark.asyncio
async def test_every_word_must_be_in_the_picture(client, db):
    both = await _page(db, "w1", "Yeah..\nTHANK YOU")
    one = await _page(db, "w2", "thank goodness")
    await _page(db, "w3", "")
    await db.commit()

    assert await _found(client, "thank") == {both.id, one.id}
    assert await _found(client, "THANK  you") == {both.id}, "case and extra spaces don't matter"
    assert await _found(client, "you thank") == {both.id}, "order doesn't matter"


@pytest.mark.asyncio
async def test_a_word_inside_text_without_spaces_is_found(client, db):
    page = await _page(db, "w4", "その身体だけな")
    await db.commit()
    assert await _found(client, "身体") == {page.id}


@pytest.mark.asyncio
async def test_any_readers_text_counts(client, db):
    # A second reader (one better at a language) may read a word the first missed.
    page = await _page(db, "w5", "ュバ", "ユバァ")
    await db.commit()
    assert await _found(client, "ユバ") == {page.id}


@pytest.mark.asyncio
async def test_wildcards_are_plain_characters(client, db):
    percent = await _page(db, "w6", "100% done")
    await _page(db, "w7", "100 done")
    await db.commit()
    assert await _found(client, "100%") == {percent.id}
    assert await _found(client, "_") == set()


@pytest.mark.asyncio
async def test_words_compose_with_other_filters_and_counts(client, db):
    still = await _page(db, "w8", "HELLO")
    await _page(db, "w9", "HELLO")
    video = await _img(db, "wa" * 32, mime="video/mp4")
    db.add(PictureText(image_record_id=video.id, reader="ppocr", model="m", text="HELLO"))
    await db.commit()

    assert still.id in await _found(client, "hello", media="image")
    assert video.id not in await _found(client, "hello", media="image")
    facets = await (await client.get("/api/gallery/facets", query_string={"words": "hello"})).get_json()
    assert facets["total"] == 3

    saved = await client.post("/api/saved-searches", json={
        "name": "Hello pages", "query": {"words": "hello", "media": "image"},
    })
    assert saved.status_code in (200, 201), await saved.get_json()
