"""Search by description: pictures ranked by cosine distance to the text
encoder's vector, composed with the gallery filters, and the routes that run
it, report what's missing and start the download. The text encoder itself is
replaced here; tests/test_text_encoder.py covers it."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.models import ImageRecord, Tag, TagKind
from backend.app.models.tag import image_tag
from backend.app.services.gallery_service import GalleryService
from backend.app.services.ml import text_encoder

pytestmark = pytest.mark.integration


def _vec(*head):
    v = [0.0] * 1152
    for i, x in enumerate(head):
        v[i] = float(x)
    return v


async def _img(db, n, emb):
    rec = ImageRecord(
        path=f"/media/content/desc/{n}.jpg", sha256=f"d{n:063d}",
        size_bytes=1, mime="image/jpeg", width=1, height=1,
        origin="imported_filesystem", integrity_status="unknown",
        siglip_embedding=emb,
    )
    rec.created_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC) - timedelta(minutes=n)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


@pytest.mark.asyncio
async def test_describe_ranks_closest_to_the_text_vector_first(db):
    far = await _img(db, 1, _vec(0, 1))
    best = await _img(db, 2, _vec(1, 0.05))
    mid = await _img(db, 3, _vec(1, 1))
    await _img(db, 4, None)                      # not embedded yet: left out
    res = await GalleryService(db).describe(_vec(1, 0), limit=10)
    assert [i.id for i in res] == [best.id, mid.id, far.id]


@pytest.mark.asyncio
async def test_describe_composes_with_the_filters(db):
    await _img(db, 1, _vec(1, 0))                # best match, but untagged
    tagged = await _img(db, 2, _vec(1, 1))
    tag = Tag(name="t", kind=TagKind.general)
    db.add(tag)
    await db.flush()
    await db.execute(image_tag.insert().values(
        image_record_id=tagged.id, tag_id=tag.id, source="manual"))
    res = await GalleryService(db).describe(_vec(1, 0), limit=10, tag_ids=[tag.id])
    assert [i.id for i in res] == [tagged.id]


@pytest.mark.asyncio
async def test_describe_limit_is_bounded(db):
    with pytest.raises(ValueError):
        await GalleryService(db).describe(_vec(1), limit=0)


def _ready(monkeypatch, vector=None, missing=()):
    monkeypatch.setattr(text_encoder, "supported", lambda name: True)
    monkeypatch.setattr(text_encoder, "missing_files", lambda name: list(missing))
    asked = []

    def fake_encode(model_name, text):
        asked.append((model_name, text))
        return vector or _vec(1, 0)

    monkeypatch.setattr(text_encoder, "encode_text", fake_encode)
    return asked


@pytest.mark.asyncio
async def test_describe_route_ranks_and_passes_the_model_and_words(client, db, monkeypatch):
    asked = _ready(monkeypatch)
    far = await _img(db, 1, _vec(0, 1))
    best = await _img(db, 2, _vec(1, 0))
    await db.commit()

    resp = await client.get("/api/gallery/describe", query_string={"q": "  red umbrella "})
    assert resp.status_code == 200
    body = await resp.get_json()
    assert [i["id"] for i in body["images"]] == [best.id, far.id]
    assert body["next_cursor"] is None
    assert asked[0][1] == "red umbrella"
    assert asked[0][0]                         # the model ml_settings names


@pytest.mark.asyncio
async def test_describe_route_asks_for_the_download_when_files_are_missing(client, monkeypatch):
    asked = _ready(monkeypatch, missing=["tokenizer.json"])
    resp = await client.get("/api/gallery/describe?q=cat")
    assert resp.status_code == 409
    body = await resp.get_json()
    assert body["missing"] == ["tokenizer.json"]
    assert body["ready"] is False and body["fetching"] is False
    assert asked == []                         # the encoder isn't started


@pytest.mark.asyncio
async def test_describe_route_reports_an_encoder_that_fails(client, monkeypatch):
    _ready(monkeypatch)

    def broken(model_name, text):
        raise text_encoder.TextEncoderError("failed", "out of memory")

    monkeypatch.setattr(text_encoder, "encode_text", broken)
    resp = await client.get("/api/gallery/describe?q=cat")
    assert resp.status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["", "   ", "x" * 201])
async def test_describe_route_refuses_empty_or_long_words(client, q):
    resp = await client.get("/api/gallery/describe", query_string={"q": q})
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_setup_queues_the_download_once(client, monkeypatch):
    _ready(monkeypatch, missing=["model.safetensors"])
    from backend.app.tasks import maintenance

    queued = []
    monkeypatch.setattr(maintenance.fetch_search_model, "delay", lambda: queued.append(1))
    resp = await client.post("/api/gallery/describe/setup")
    assert resp.status_code == 202
    assert (await resp.get_json())["fetching"] is True
    assert queued == [1]


@pytest.mark.asyncio
async def test_setup_does_nothing_when_the_files_are_there(client, monkeypatch):
    _ready(monkeypatch)
    from backend.app.tasks import maintenance

    queued = []
    monkeypatch.setattr(maintenance.fetch_search_model, "delay", lambda: queued.append(1))
    resp = await client.post("/api/gallery/describe/setup")
    assert resp.status_code == 200
    assert (await resp.get_json())["ready"] is True
    assert queued == []


@pytest.mark.asyncio
async def test_status_reports_an_unsupported_model(client, monkeypatch):
    monkeypatch.setattr(text_encoder, "supported", lambda name: False)
    monkeypatch.setattr(text_encoder, "missing_files", lambda name: [])
    body = await (await client.get("/api/gallery/describe/status")).get_json()
    assert body["supported"] is False and body["ready"] is False


async def _switch(client, on):
    resp = await client.patch("/api/ml/settings", json={"describe_search_enabled": on})
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_switched_off_search_refuses_and_never_starts_the_encoder(client, monkeypatch):
    asked = _ready(monkeypatch)
    await _switch(client, False)
    resp = await client.get("/api/gallery/describe?q=cat")
    assert resp.status_code == 409
    assert (await resp.get_json())["enabled"] is False
    assert asked == []


@pytest.mark.asyncio
async def test_switched_off_search_refuses_the_download(client, monkeypatch):
    _ready(monkeypatch, missing=["tokenizer.json"])
    from backend.app.tasks import maintenance

    queued = []
    monkeypatch.setattr(maintenance.fetch_search_model, "delay", lambda: queued.append(1))
    await _switch(client, False)
    resp = await client.post("/api/gallery/describe/setup")
    assert resp.status_code == 409
    assert queued == []


@pytest.mark.asyncio
async def test_status_reports_the_switch_and_it_turns_back_on(client, monkeypatch):
    _ready(monkeypatch)
    status = await (await client.get("/api/gallery/describe/status")).get_json()
    assert status["enabled"] is True                 # on by default
    await _switch(client, False)
    status = await (await client.get("/api/gallery/describe/status")).get_json()
    assert status["enabled"] is False
    await _switch(client, True)
    assert (await client.get("/api/gallery/describe?q=cat")).status_code == 200


@pytest.mark.asyncio
async def test_the_switch_takes_only_true_or_false(client):
    resp = await client.patch("/api/ml/settings", json={"describe_search_enabled": "off"})
    assert resp.status_code == 400
