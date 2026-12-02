"""Find a picture you already have: a dropped picture comes back as the same
file, its near copies, and the closest-looking pictures, only from what the
account sees, and nothing of it is kept. The search model is replaced here;
tests/test_text_encoder.py covers the helper."""

import hashlib
import io
from datetime import UTC, datetime

import pytest
from PIL import Image
from sqlalchemy import func, select
from werkzeug.datastructures import FileStorage

from backend.app.models import ImageRecord
from backend.app.services.ml import text_encoder
from backend.app.utils.phash import compute_phash

pytestmark = pytest.mark.integration


def _png(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.save(out, format="PNG")
    return out.getvalue()


def _gradient(size=(256, 256)) -> Image.Image:
    """A picture with structure a perceptual hash can see: a diagonal
    gradient with a dark block in one corner."""
    w, h = size
    picture = Image.new("RGB", size)
    picture.putdata([
        ((x * 255) // w, (y * 255) // h, 128) for y in range(h) for x in range(w)
    ])
    picture.paste((10, 10, 10), (0, 0, w // 3, h // 3))
    return picture


def _other() -> Image.Image:
    """A different picture: stripes, nothing like the gradient."""
    picture = Image.new("RGB", (256, 256))
    picture.putdata([(255, 255, 255) if (x // 16) % 2 else (0, 0, 0)
                     for y in range(256) for x in range(256)])
    return picture


def _vec(*head):
    v = [0.0] * 1152
    for i, x in enumerate(head):
        v[i] = float(x)
    return v


async def _store(db, data: bytes, n: int, emb=None, hashed=True) -> ImageRecord:
    """A library picture of `data`. `hashed=False` leaves out its perceptual
    hash, so it can only be found by its file or by how it looks."""
    with Image.open(io.BytesIO(data)) as im:
        phash, (w, h) = (compute_phash(im) if hashed else None), im.size
    rec = ImageRecord(
        path=f"/media/content/lookup/{n}.png", sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data), mime="image/png", width=w, height=h, phash=phash,
        origin="imported_filesystem", integrity_status="unknown", siglip_embedding=emb,
    )
    rec.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rec.effective_date = rec.created_at
    db.add(rec)
    await db.flush()
    return rec


async def _lookup(client, data: bytes):
    resp = await client.post(
        "/api/gallery/lookup",
        files={"file": FileStorage(io.BytesIO(data), filename="dropped.png")},
    )
    return resp.status_code, await resp.get_json()


@pytest.fixture(autouse=True)
def _no_search_model(monkeypatch):
    """Each test starts with the search model's files missing, as on a
    server that never downloaded them; the test environment has no model and
    no huggingface_hub to look one up with. `_search_ready` supplies them."""
    monkeypatch.setattr(text_encoder, "supported", lambda name: True)
    monkeypatch.setattr(text_encoder, "missing_files", lambda name: ["model.safetensors"])
    monkeypatch.setattr(text_encoder, "missing_image_files", lambda name: ["model.safetensors"])


def _search_ready(monkeypatch, vector):
    monkeypatch.setattr(text_encoder, "supported", lambda name: True)
    monkeypatch.setattr(text_encoder, "missing_files", lambda name: [])
    monkeypatch.setattr(text_encoder, "missing_image_files", lambda name: [])
    asked = []

    def fake_encode(model_name, data):
        asked.append(data)
        return vector

    monkeypatch.setattr(text_encoder, "encode_image", fake_encode)
    return asked


@pytest.mark.asyncio
async def test_the_same_file_is_found_by_its_hash(client, db):
    data = _png(_gradient())
    rec = await _store(db, data, 1)
    await db.commit()
    status, body = await _lookup(client, data)
    assert status == 200
    assert [p["id"] for p in body["exact"]] == [rec.id]
    assert body["near"] == []


@pytest.mark.asyncio
async def test_a_resized_copy_is_found_as_a_near_copy(client, db):
    rec = await _store(db, _png(_gradient()), 1)
    await _store(db, _png(_other()), 2)
    await db.commit()
    status, body = await _lookup(client, _png(_gradient().resize((128, 128))))
    assert status == 200
    assert body["exact"] == []
    assert [p["id"] for p in body["near"]] == [rec.id]
    assert body["near"][0]["distance"] <= 24
    assert body["file"] == {"width": 128, "height": 128, "is_picture": True}


@pytest.mark.asyncio
async def test_an_unrelated_picture_finds_neither(client, db):
    await _store(db, _png(_gradient()), 1)
    await db.commit()
    _status, body = await _lookup(client, _png(_other()))
    assert body["exact"] == []
    assert body["near"] == []


@pytest.mark.asyncio
async def test_nothing_of_the_dropped_picture_is_kept(client, db):
    await _store(db, _png(_gradient()), 1)
    await db.commit()
    await _lookup(client, _png(_other()))
    count = (await db.execute(select(func.count()).select_from(ImageRecord))).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_the_closest_looking_pictures_come_from_the_search_model(client, db, monkeypatch):
    asked = _search_ready(monkeypatch, _vec(1, 0))
    same = _png(_gradient())
    exact = await _store(db, same, 1, emb=_vec(1, 0))
    far = await _store(db, _png(_other()), 2, emb=_vec(0, 1), hashed=False)
    close = await _store(db, _png(_gradient((200, 100))), 3, emb=_vec(1, 0.1), hashed=False)
    await db.commit()
    _status, body = await _lookup(client, same)
    assert asked == [same]
    # The exact match is listed once, under exact, not again under looks like.
    assert [p["id"] for p in body["looks_like"]] == [close.id, far.id]
    assert [p["id"] for p in body["exact"]] == [exact.id]
    assert body["looks_like_unavailable"] is None


@pytest.mark.asyncio
async def test_looks_like_says_why_when_search_is_off(client, db, monkeypatch):
    _search_ready(monkeypatch, _vec(1, 0))
    resp = await client.patch("/api/ml/settings", json={"describe_search_enabled": False})
    assert resp.status_code == 200
    _status, body = await _lookup(client, _png(_gradient()))
    assert body["looks_like"] is None
    assert "turned off" in body["looks_like_unavailable"]


@pytest.mark.asyncio
async def test_a_file_that_isnt_a_picture_only_gets_the_hash_check(client, db):
    status, body = await _lookup(client, b"not a picture at all")
    assert status == 200
    assert body["file"]["is_picture"] is False
    assert body["near"] == []
    assert body["looks_like"] is None


@pytest.mark.asyncio
async def test_a_viewer_finds_nothing_it_cannot_see(client_as, db):
    data = _png(_gradient())
    await _store(db, data, 1)
    await db.commit()
    async with client_as("viewer") as viewer:
        _status, body = await _lookup(viewer, data)
    assert body["exact"] == []
    assert body["near"] == []


@pytest.mark.asyncio
async def test_a_request_without_a_file_is_refused(client):
    resp = await client.post("/api/gallery/lookup", form={"other": "x"})
    assert resp.status_code == 400
