"""Japanese pages re-read by manga-ocr: a page the translation service named
Japanese is queued once while text reading and the Japanese switch are both
on; its job goes to an agent that runs it, in the text family, carrying the
boxes PP-OCRv5 found; manga-ocr's lines are a second row beside PP-OCRv5's;
and a new PP-OCRv5 reading takes back the finished re-read so it can run
again on the new boxes."""
import pytest
from sqlalchemy import select

from backend.app.models import GpuJob, ImportSettings, MLSettings, PictureText
from backend.app.services.ml.gpu_jobs import GpuJobService
from backend.app.tasks import gpu_queue
from tests.doubles import bound_session_factory as _sf
from tests.factories import agent_headers as _agent
from tests.factories import make_image
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration

BOX = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.2], [0.1, 0.2]]
BOX2 = [[0.5, 0.5], [0.6, 0.5], [0.6, 0.9], [0.5, 0.9]]


# --- Queuing -----------------------------------------------------------------


def _switches(db, *, reading=True, japanese=True):
    ml = db.execute(select(MLSettings).where(MLSettings.id == 1)).scalar_one()
    ml.text_reading_enabled = reading
    ml.text_reading_japanese_enabled = japanese
    db.flush()


def _named(db, sha, language, confidence, text="ことば"):
    pic = make_image(db, sha * 32)
    db.add(PictureText(
        image_record_id=pic.id, reader="ppocr", model="m", text=text,
        lines=[{"text": text, "score": 0.9, "box": BOX}] if text else [],
        language=language, language_confidence=confidence,
    ))
    db.flush()
    return pic


def _queued(db) -> list[int]:
    return sorted(db.execute(
        select(GpuJob.image_record_id).where(GpuJob.task == "text_ja")
    ).scalars())


def test_pages_named_japanese_are_queued_once(db_sync, monkeypatch):
    monkeypatch.setattr(gpu_queue, "_sync_session_factory", lambda: _sf(db_sync))
    _switches(db_sync)
    # The translation service's trust: Japanese is trusted at any confidence,
    # as for translation, and a regional tag is still Japanese.
    sure = _named(db_sync, "j1", "ja", 0.98)
    unsure = _named(db_sync, "j2", "ja", 0.40)
    regional = _named(db_sync, "j3", "ja-JP", 0.95)
    _named(db_sync, "j4", "en", 0.99)
    _named(db_sync, "j5", "zh", 0.95)
    _named(db_sync, "j6", None, None)
    _named(db_sync, "j7", "ja", 0.98, text="")      # no words to re-read
    done = _named(db_sync, "j8", "ja", 0.98)
    db_sync.add(GpuJob(image_record_id=done.id, task="text_ja", status="done"))
    db_sync.flush()

    gpu_queue.enqueue_text_reading()
    gpu_queue.enqueue_text_reading()
    assert _queued(db_sync) == sorted([sure.id, unsure.id, regional.id, done.id])
    assert db_sync.execute(
        select(GpuJob.status).where(GpuJob.image_record_id == done.id, GpuJob.task == "text_ja")
    ).scalars().all() == ["done"]


def test_a_page_the_translation_service_has_read_is_not_re_read(db_sync, monkeypatch):
    # The service reads Japanese pages with manga-ocr itself. A picture it
    # could not read is still re-read by the agent.
    monkeypatch.setattr(gpu_queue, "_sync_session_factory", lambda: _sf(db_sync))
    _switches(db_sync)
    read = _named(db_sync, "k1", "ja", 0.98)
    refused = _named(db_sync, "k2", "ja", 0.98)
    db_sync.add_all([
        PictureText(image_record_id=read.id, reader="interpreter", model="m", text="ことば"),
        PictureText(image_record_id=refused.id, reader="interpreter", model="not read",
                    text="", error="HTTP 400: not a picture"),
    ])
    db_sync.flush()

    gpu_queue.enqueue_text_reading()
    assert _queued(db_sync) == [refused.id]


def test_a_latin_language_must_clear_the_confidence_floor(db_sync, monkeypatch):
    # Not Japanese at all, but the trust is translation's: a language the
    # service is unsure of is no language.
    monkeypatch.setattr(gpu_queue, "_sync_session_factory", lambda: _sf(db_sync))
    _switches(db_sync)
    cfg = db_sync.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    cfg.translation_min_confidence = 0.9
    db_sync.flush()
    _named(db_sync, "j9", "fr", 0.5)
    gpu_queue.enqueue_text_reading()
    assert _queued(db_sync) == []


@pytest.mark.parametrize(("reading", "japanese"), [(True, False), (False, True)])
def test_nothing_is_queued_unless_both_switches_are_on(db_sync, monkeypatch, reading, japanese):
    monkeypatch.setattr(gpu_queue, "_sync_session_factory", lambda: _sf(db_sync))
    _switches(db_sync, reading=reading, japanese=japanese)
    _named(db_sync, "ja", "ja", 0.98)
    gpu_queue.enqueue_text_reading()
    assert _queued(db_sync) == []


# --- The job -----------------------------------------------------------------


async def _lease(client, hdr, tasks=("text", "text_ja"), family="text") -> list[dict]:
    resp = await client.post("/api/gpu/jobs/lease", json={
        "agent_id": "a1", "batch_size": 8, "tasks": list(tasks), "family": family,
    }, headers=hdr)
    return (await resp.get_json())["jobs"]


async def _submit(client, hdr, job_id, lines, reader="manga-ocr"):
    return await client.post("/api/gpu/jobs/submit_text", json={
        "agent_id": "a1", "job_id": job_id, "reader": reader,
        "model": "kha-white/manga-ocr-base · manga-ocr 0.1.14", "lines": lines,
        "seconds": 0.2,
    }, headers=hdr)


async def _japanese_page(db, sha):
    pic = await _img(db, sha * 32)
    db.add(PictureText(
        image_record_id=pic.id, reader="ppocr", model="m", text="ュバ\n=#TE",
        lines=[
            {"text": "ュバ", "score": 0.7, "box": BOX},
            {"text": "=#TE", "score": 0.3, "box": BOX2},
        ],
        language="ja", language_confidence=0.97,
    ))
    await GpuJobService(db).enqueue(pic.id, "text_ja")
    await db.commit()
    return pic.id


@pytest.mark.asyncio
async def test_a_japanese_job_goes_only_to_an_agent_that_runs_it(client, db):
    await _japanese_page(db, "k1")
    hdr = await _agent(client)
    assert await _lease(client, hdr, tasks=("text",)) == []
    assert await _lease(client, hdr, family="pictures") == []
    [job] = await _lease(client, hdr)
    assert job["task"] == "text_ja"
    assert job["boxes"] == [BOX, BOX2], "the lines PP-OCRv5 found, in order"


@pytest.mark.asyncio
async def test_manga_ocr_lines_are_a_second_row_beside_the_text_readers(client, db):
    pic_id = await _japanese_page(db, "k2")
    hdr = await _agent(client)
    [job] = await _lease(client, hdr)

    # A text_ja job is manga-ocr's to answer.
    assert (await _submit(client, hdr, job["job_id"], [], reader="ppocr")).status_code == 400
    resp = await _submit(client, hdr, job["job_id"], [
        {"text": "ユバァ", "box": BOX},          # manga-ocr gives no score
        {"text": "ツキッ", "box": BOX2},
    ])
    assert resp.status_code == 200
    assert (await resp.get_json())["stored"] == 2

    db.expire_all()
    rows = {r.reader: r for r in (await db.execute(
        select(PictureText).where(PictureText.image_record_id == pic_id)
    )).scalars()}
    assert set(rows) == {"ppocr", "manga-ocr"}
    assert rows["manga-ocr"].text == "ユバァ\nツキッ"
    assert rows["manga-ocr"].lines[0] == {"text": "ユバァ", "score": None, "box": BOX}
    assert rows["ppocr"].text == "ュバ\n=#TE", "the text reader's row is kept"
    assert rows["ppocr"].language == "ja", "and so is its language"

    # Both readers' words find the picture.
    found = await (await client.get(
        "/api/gallery/scroll", query_string={"words": "ユバァ"},
    )).get_json()
    assert [i["id"] for i in found["images"]] == [pic_id]


@pytest.mark.asyncio
async def test_a_new_text_reading_takes_back_the_finished_japanese_job(client, db):
    pic_id = await _japanese_page(db, "k3")
    held = await _japanese_page(db, "k4")
    await db.execute(GpuJob.__table__.update().where(
        GpuJob.image_record_id == pic_id, GpuJob.task == "text_ja",
    ).values(status="done"))
    await GpuJobService(db).enqueue(pic_id, "text")
    await GpuJobService(db).enqueue(held, "text")
    await db.execute(GpuJob.__table__.update().where(
        GpuJob.image_record_id == held, GpuJob.task == "text_ja",
    ).values(status="leased", lease_token="a2"))
    await db.commit()
    hdr = await _agent(client)

    for job in await _lease(client, hdr, tasks=("text",)):
        resp = await _submit(client, hdr, job["job_id"], [
            {"text": "ユバ", "score": 0.9, "box": BOX},
        ], reader="ppocr")
        assert resp.status_code == 200

    left = (await db.execute(
        select(GpuJob.image_record_id, GpuJob.status).where(GpuJob.task == "text_ja")
    )).all()
    assert left == [(held, "leased")], "a job the agent holds finishes"


# --- The switch and progress -------------------------------------------------


@pytest.mark.asyncio
async def test_the_switch_queues_and_takes_back_what_waits(client, db, monkeypatch):
    queued = []
    monkeypatch.setattr(gpu_queue.enqueue_text_reading, "delay", lambda: queued.append(1))
    await client.patch("/api/ml/settings", json={"text_reading_enabled": True})
    assert queued == [1]

    on = await client.patch("/api/ml/settings", json={"text_reading_japanese_enabled": True})
    assert on.status_code == 200
    assert (await on.get_json())["text_reading_japanese_enabled"] is True
    assert queued == [1, 1]

    waiting = await _japanese_page(db, "k5")
    off = await client.patch("/api/ml/settings", json={"text_reading_japanese_enabled": False})
    assert off.status_code == 200
    left = (await db.execute(
        select(GpuJob.id).where(GpuJob.image_record_id == waiting, GpuJob.task == "text_ja")
    )).all()
    assert left == []

    bad = await client.patch("/api/ml/settings", json={"text_reading_japanese_enabled": "yes"})
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_progress_counts_the_japanese_re_reads(client, db):
    a = await _img(db, "k6" * 32)
    b = await _img(db, "k7" * 32)
    c = await _img(db, "k8" * 32)
    db.add(GpuJob(image_record_id=a.id, task="text_ja", status="done"))
    db.add(GpuJob(image_record_id=b.id, task="text_ja", status="pending"))
    db.add(GpuJob(image_record_id=c.id, task="text_ja", status="leased", lease_token="a1"))
    await db.commit()
    st = await (await client.get("/api/gpu/text/status")).get_json()
    assert st["japanese"] == {"pending": 2, "done": 1, "error": 0}
