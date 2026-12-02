"""Name guesses: the 'names' GPU job leases with the picture's figures, its
guesses replace that tagger's earlier set, it waits behind other GPU work,
and only the guess-handling code reads the table."""
import re
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.app.models import GpuJob, ImageRegion, NameGuess, Tag, TagKind
from backend.app.models.tag import image_tag
from backend.app.services.ml.gpu_jobs import GpuJobService
from backend.app.services.ml.name_guesses import NAME_MODELS, enqueue_statement
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration


async def _figure(db, image_id: int, bbox=(0.1, 0.1, 0.4, 0.6)) -> int:
    reg = ImageRegion(
        image_record_id=image_id, kind="figure",
        rx=bbox[0], ry=bbox[1], rw=bbox[2], rh=bbox[3],
        ccip_embedding=[0.1] * 768, embedding_version="ccip-test",
    )
    db.add(reg)
    await db.flush()
    return reg.id


async def _character(db, image_id: int, name: str, source: str = "manual") -> None:
    tag = Tag(name=name, kind=TagKind.character)
    db.add(tag)
    await db.flush()
    await db.execute(image_tag.insert().values(
        image_record_id=image_id, tag_id=tag.id, source=source,
    ))


async def _agent(client) -> dict:
    token = (await (await client.post("/api/gpu/token/rotate")).get_json())["token"]
    return {"Authorization": f"Bearer {token}"}


async def _lease(client, hdr, n: int = 8) -> list[dict]:
    resp = await client.post(
        "/api/gpu/jobs/lease",
        json={"agent_id": "a1", "batch_size": n, "tasks": ["names"]}, headers=hdr,
    )
    return (await resp.get_json())["jobs"]


@pytest.mark.asyncio
async def test_a_names_job_leases_with_its_figures_and_stores_its_guesses(client, db):
    img = await _img(db, "n1" * 32)
    other = await _img(db, "n2" * 32)
    fig = await _figure(db, img.id)
    foreign = await _figure(db, other.id)
    await GpuJobService(db).enqueue(img.id, "names")
    await db.commit()
    hdr = await _agent(client)

    job = (await _lease(client, hdr))[0]
    assert job["task"] == "names"
    assert job["name_models"] == list(NAME_MODELS)
    assert job["figures"] == [{"region_id": fig, "bbox": [0.1, 0.1, 0.4, 0.6]}]

    resp = await client.post("/api/gpu/jobs/submit_names", json={
        "agent_id": "a1", "job_id": job["job_id"], "models": ["pixai-v0.9"],
        "guesses": [
            {"model": "pixai-v0.9", "name": "nicole_watterson", "category": "character",
             "score": 0.91, "region_id": None, "bbox": None},
            {"model": "pixai-v0.9", "name": "the_amazing_world_of_gumball",
             "category": "copyright", "score": 0.91},
            {"model": "pixai-v0.9", "name": "nicole_watterson", "category": "character",
             "score": 0.88, "region_id": fig, "bbox": [0.1, 0.1, 0.4, 0.6]},
            # A region on another picture is not this guess's figure.
            {"model": "pixai-v0.9", "name": "penny_fitzgerald", "category": "character",
             "score": 0.4, "region_id": foreign, "bbox": [0.5, 0.1, 0.4, 0.6]},
            {"model": "pixai-v0.9", "name": "x", "category": "general", "score": 0.9},
        ],
    }, headers=hdr)
    assert resp.status_code == 200
    assert (await resp.get_json())["stored"] == 4

    rows = (await db.execute(
        select(NameGuess).where(NameGuess.image_record_id == img.id).order_by(NameGuess.id)
    )).scalars().all()
    assert [(r.name, r.category, r.region_id) for r in rows] == [
        ("nicole_watterson", "character", None),
        ("the_amazing_world_of_gumball", "copyright", None),
        ("nicole_watterson", "character", fig),
        ("penny_fitzgerald", "character", None),
    ]
    assert (rows[3].rx, rows[3].rw) == (0.5, 0.4)
    st = await (await client.get("/api/gpu/status")).get_json()
    assert st["done"] == 1 and st["leased"] == 0


@pytest.mark.asyncio
async def test_a_rerun_replaces_only_that_taggers_guesses(client, db):
    img = await _img(db, "n3" * 32)
    db.add(NameGuess(image_record_id=img.id, model="pixai-v0.9", name="old_guess",
                     category="character", score=0.5))
    db.add(NameGuess(image_record_id=img.id, model="wd-eva02-large-v3", name="kept",
                     category="character", score=0.6))
    await GpuJobService(db).enqueue(img.id, "names")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr))[0]

    # The tagger ran and found nothing: its old guess goes, the other stays.
    resp = await client.post("/api/gpu/jobs/submit_names", json={
        "agent_id": "a1", "job_id": job["job_id"], "models": ["pixai-v0.9"], "guesses": [],
    }, headers=hdr)
    assert resp.status_code == 200

    names = (await db.execute(
        select(NameGuess.name).where(NameGuess.image_record_id == img.id)
    )).scalars().all()
    assert names == ["kept"]


@pytest.mark.asyncio
async def test_a_names_job_waits_behind_other_gpu_work(client, db):
    first = await _img(db, "n4" * 32)
    later = await _img(db, "n5" * 32)
    await GpuJobService(db).enqueue(first.id, "names")
    await GpuJobService(db).enqueue(later.id, "ccip")
    await db.commit()
    hdr = await _agent(client)

    assert [j["task"] for j in await _lease(client, hdr, n=1)] == ["ccip"]
    assert [j["task"] for j in await _lease(client, hdr, n=1)] == ["names"]


@pytest.mark.asyncio
async def test_a_lease_by_family_gets_only_that_familys_jobs(client, db):
    # An agent that keeps one set of models loaded asks for one family at a
    # time: the name taggers' jobs, or the picture work.
    a = await _img(db, "n7" * 32)
    b = await _img(db, "n8" * 32)
    await GpuJobService(db).enqueue(a.id, "names")
    await GpuJobService(db).enqueue(b.id, "ccip")
    await db.commit()
    hdr = await _agent(client)

    async def lease(family):
        resp = await client.post("/api/gpu/jobs/lease", headers=hdr, json={
            "agent_id": "a1", "batch_size": 8, "tasks": ["names", "heads"],
            "family": family,
        })
        return [j["task"] for j in (await resp.get_json())["jobs"]]

    assert await lease("names") == ["names"]
    assert await lease("names") == []
    assert await lease("pictures") == ["ccip"]


@pytest.mark.asyncio
async def test_each_scope_queues_its_own_pictures_once(db):
    tagged = await _img(db, "n6" * 32)
    await _figure(db, tagged.id)
    await _character(db, tagged.id, "Raven")
    auto_only = await _img(db, "n7" * 32)
    await _figure(db, auto_only.id)
    await _character(db, auto_only.id, "Ghost", source="ccip_auto")
    untagged = await _img(db, "n8" * 32)
    await _figure(db, untagged.id)
    no_figure = await _img(db, "n9" * 32)
    video = await _img(db, "na" * 32, mime="video/mp4")
    await _figure(db, video.id)
    await db.flush()

    def queued():
        return select(GpuJob.image_record_id).where(GpuJob.task == "names")

    await db.execute(enqueue_statement("tagged"))
    assert set((await db.execute(queued())).scalars()) == {tagged.id}

    await db.execute(enqueue_statement("untagged"))
    await db.execute(enqueue_statement("untagged"))
    got = list((await db.execute(queued())).scalars())
    assert sorted(got) == sorted([tagged.id, untagged.id])
    assert no_figure.id not in got and video.id not in got and auto_only.id not in got


def test_only_the_guess_code_reads_the_name_guess_table():
    # Training, references, auto-apply and retraction must never see a guess.
    # Every module naming the model or its service is listed here.
    # The look-alike groups only show the names beside a group.
    allowed = {
        "models/__init__.py", "models/name_guess.py",
        "services/ml/name_guesses.py", "api/gpu.py", "tasks/gpu_queue.py",
        "services/ml/character_groups.py",
    }
    root = Path(__file__).resolve().parents[1] / "backend" / "app"
    pattern = re.compile(r"\bNameGuess\b|\bname_guesses\b|\bname_guess\b")
    users = set()
    for path in root.rglob("*.py"):
        code = "\n".join(
            line for line in path.read_text().splitlines()
            if not line.lstrip().startswith("#")
        )
        if pattern.search(code):
            users.add(path.relative_to(root).as_posix())
    assert "services/ml/name_guesses.py" in users
    assert users <= allowed, f"unexpected readers: {sorted(users - allowed)}"


@pytest.mark.asyncio
async def test_a_names_job_sent_as_regions_leaves_the_pictures_regions_alone(client, db):
    # An agent build without the names task submits it as an empty region pass.
    img = await _img(db, "nb" * 32)
    fig = await _figure(db, img.id)
    await GpuJobService(db).enqueue(img.id, "names")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr))[0]

    resp = await client.post("/api/gpu/jobs/submit", json={
        "agent_id": "a1", "job_id": job["job_id"], "regions": [],
        "replace_kinds": ["figure", "face", "concept", "panel"],
    }, headers=hdr)
    assert resp.status_code == 400

    left = (await db.execute(
        select(ImageRegion.id).where(ImageRegion.image_record_id == img.id)
    )).scalars().all()
    assert left == [fig]
