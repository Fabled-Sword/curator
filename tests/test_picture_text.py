"""Reading the text in pictures: a 'text' job goes only to an agent that runs
it and only in its own family, its lines replace the reader's earlier text,
each still picture is queued once, and the Settings switch queues the library
and takes back what is still waiting."""
import pytest
from sqlalchemy import func, select

from backend.app.models import GpuJob, PictureText
from backend.app.services.ml.gpu_jobs import GpuJobService
from backend.app.services.ml.picture_text import enqueue_statement
from backend.app.tasks import gpu_queue
from tests.factories import agent_headers as _agent
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration

BOX = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.2], [0.1, 0.2]]


async def _lease(client, hdr, tasks=("text",), family=None, n: int = 8) -> list[dict]:
    body = {"agent_id": "a1", "batch_size": n, "tasks": list(tasks)}
    if family:
        body["family"] = family
    resp = await client.post("/api/gpu/jobs/lease", json=body, headers=hdr)
    return (await resp.get_json())["jobs"]


async def _submit(client, hdr, job_id: int, lines: list, **extra):
    return await client.post("/api/gpu/jobs/submit_text", json={
        "agent_id": "a1", "job_id": job_id, "model": "PP-OCRv5 server · RapidOCR 3.10.0",
        "lines": lines, "seconds": 0.21, **extra,
    }, headers=hdr)


@pytest.mark.asyncio
async def test_a_text_job_goes_only_to_an_agent_that_runs_it_in_its_own_family(client, db):
    pic = await _img(db, "t1" * 32)
    other = await _img(db, "t2" * 32)
    await GpuJobService(db).enqueue(pic.id, "text")
    await GpuJobService(db).enqueue(other.id, "ccip")
    await db.commit()
    hdr = await _agent(client)

    # An agent build without the text reader never receives a text job.
    assert [j["task"] for j in await _lease(client, hdr, tasks=("names",), family="text")] == []
    assert [j["task"] for j in await _lease(client, hdr, tasks=("text",), family="pictures")] == ["ccip"]
    assert [j["task"] for j in await _lease(client, hdr, tasks=("text",), family="names")] == []
    assert [j["task"] for j in await _lease(client, hdr, tasks=("text",), family="text")] == ["text"]


@pytest.mark.asyncio
async def test_a_text_job_stores_its_lines_and_a_rerun_replaces_them(client, db):
    pic = await _img(db, "t3" * 32)
    pic_id = pic.id
    await GpuJobService(db).enqueue(pic_id, "text")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr))[0]

    resp = await _submit(client, hdr, job["job_id"], [
        {"text": "その身体だけな", "score": 0.98, "box": BOX},
        {"text": " ONLY ", "score": 0.91, "box": BOX},
        {"text": "", "score": 0.9, "box": BOX},                 # nothing read
        {"text": "x", "score": "high", "box": BOX},             # no number
        {"text": "y", "score": 0.5, "box": [[0, 0], [1, 1]]},   # not four corners
    ])
    assert resp.status_code == 200
    assert (await resp.get_json())["stored"] == 2

    row = (await db.execute(
        select(PictureText).where(PictureText.image_record_id == pic_id)
    )).scalar_one()
    assert row.reader == "ppocr"
    assert row.text == "その身体だけな\nONLY"
    assert [line["text"] for line in row.lines] == ["その身体だけな", "ONLY"]
    assert row.lines[0]["box"] == BOX
    assert row.seconds == 0.21
    assert (await db.execute(select(GpuJob.status).where(GpuJob.id == job["job_id"]))).scalar_one() == "done"

    # Interpreter names the language of what was read.
    await db.execute(PictureText.__table__.update().where(PictureText.id == row.id).values(
        language="ja", language_confidence=0.97, language_engine="llm",
        language_checked_at=func.now(),
    ))
    # Read again and find nothing: the earlier text goes, one row stays, and
    # the new text waits to be asked about.
    await db.execute(GpuJob.__table__.update().where(GpuJob.id == job["job_id"]).values(status="pending"))
    await db.commit()
    again = (await _lease(client, hdr))[0]
    assert (await _submit(client, hdr, again["job_id"], [])).status_code == 200
    db.expire_all()
    rows = (await db.execute(
        select(PictureText).where(PictureText.image_record_id == pic_id)
    )).scalars().all()
    assert [(r.text, r.lines) for r in rows] == [("", [])]
    assert (rows[0].language, rows[0].language_confidence, rows[0].language_checked_at) == (
        None, None, None,
    )


@pytest.mark.asyncio
async def test_a_submit_needs_a_known_reader_a_model_and_its_own_lease(client, db):
    pic = await _img(db, "t4" * 32)
    await GpuJobService(db).enqueue(pic.id, "text")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr))[0]

    assert (await _submit(client, hdr, job["job_id"], [], reader="other")).status_code == 400
    assert (await _submit(client, hdr, job["job_id"], [], model="")).status_code == 400
    stale = await client.post("/api/gpu/jobs/submit_text", json={
        "agent_id": "someone-else", "job_id": job["job_id"], "model": "m", "lines": [],
    }, headers=hdr)
    assert stale.status_code == 409


@pytest.mark.asyncio
async def test_a_text_job_sent_as_regions_is_refused(client, db):
    # An agent build without the text reader would submit it as an empty
    # region pass and wipe the picture's regions.
    pic = await _img(db, "t5" * 32)
    await GpuJobService(db).enqueue(pic.id, "text")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr))[0]
    resp = await client.post("/api/gpu/jobs/submit", json={
        "agent_id": "a1", "job_id": job["job_id"], "regions": [],
        "replace_kinds": ["figure"],
    }, headers=hdr)
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_each_still_picture_is_queued_once(db):
    still = await _img(db, "t6" * 32)
    video = await _img(db, "t7" * 32, mime="video/mp4")
    read = await _img(db, "t8" * 32)
    db.add(GpuJob(image_record_id=read.id, task="text", status="done"))
    await db.flush()

    await db.execute(enqueue_statement())
    await db.execute(enqueue_statement())
    queued = list((await db.execute(
        select(GpuJob.image_record_id).where(GpuJob.task == "text", GpuJob.status == "pending")
    )).scalars())
    assert queued == [still.id]
    assert video.id not in queued


@pytest.mark.asyncio
async def test_the_switch_queues_the_library_and_takes_back_what_waits(client, db, monkeypatch):
    queued = []
    monkeypatch.setattr(gpu_queue.enqueue_text_reading, "delay", lambda: queued.append(1))
    waiting = await _img(db, "t9" * 32)
    held = await _img(db, "ta" * 32)
    await GpuJobService(db).enqueue(waiting.id, "text")
    db.add(GpuJob(image_record_id=held.id, task="text", status="leased", lease_token="a1"))
    await db.commit()

    on = await client.patch("/api/ml/settings", json={"text_reading_enabled": True})
    assert on.status_code == 200
    assert (await on.get_json())["text_reading_enabled"] is True
    assert queued == [1]

    # Saving another setting while it is on queues nothing more.
    await client.patch("/api/ml/settings", json={"video_max_frames": 32})
    assert queued == [1]

    off = await client.patch("/api/ml/settings", json={"text_reading_enabled": False})
    assert off.status_code == 200
    left = (await db.execute(
        select(GpuJob.image_record_id, GpuJob.status).where(GpuJob.task == "text")
    )).all()
    assert left == [(held.id, "leased")]

    bad = await client.patch("/api/ml/settings", json={"text_reading_enabled": "yes"})
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_progress_counts_jobs_and_pictures_read(client, db):
    a = await _img(db, "tb" * 32)
    b = await _img(db, "tc" * 32)
    c = await _img(db, "td" * 32)
    db.add(GpuJob(image_record_id=a.id, task="text", status="done"))
    db.add(GpuJob(image_record_id=b.id, task="text", status="done"))
    db.add(GpuJob(image_record_id=c.id, task="text", status="pending"))
    db.add(PictureText(
        image_record_id=a.id, reader="ppocr", model="m", text="HELLO",
        language="en", language_confidence=0.99, language_checked_at=func.now(),
    ))
    db.add(PictureText(image_record_id=b.id, reader="ppocr", model="m", text=""))
    await db.commit()

    st = await (await client.get("/api/gpu/text/status")).get_json()
    assert st == {
        "pending": 1, "leased": 0, "done": 2, "error": 0, "read": 2, "with_words": 1,
        "languages": [{"language": "en", "pictures": 1}], "language_waiting": 1,
        # Translation is off in a fresh install, so Interpreter names nothing.
        "interpreter": False,
        "interpreter_address": False,
        "japanese": {"pending": 0, "done": 0, "error": 0},
        # None of the three pictures has been read by the translation service.
        "interpreter_reader": {"read": 0, "with_words": 0, "failed": 0, "waiting": 3},
    }
    assert (await db.execute(select(func.count()).select_from(PictureText))).scalar_one() == 2
