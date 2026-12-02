"""Head crops: the 'heads' GPU job goes only to an agent that runs it, leases
with the picture's head boxes, stores one 'head' region per embedded head,
leaves the picture's other regions alone, and is queued once for every still
picture with a head box and no head region."""
import pytest
from sqlalchemy import select

from backend.app.models import GpuJob, ImageRegion
from backend.app.services.ml.gpu_jobs import GpuJobService
from backend.app.services.ml.head_crops import enqueue_statement
from tests.factories import make_image_async as _img

pytestmark = pytest.mark.integration

VEC = [0.01] * 768


async def _region(db, image_id: int, kind: str, detector: str | None,
                  bbox=(0.2, 0.1, 0.2, 0.2), ccip=None) -> int:
    reg = ImageRegion(
        image_record_id=image_id, kind=kind, detector_version=detector,
        rx=bbox[0], ry=bbox[1], rw=bbox[2], rh=bbox[3], ccip_embedding=ccip,
    )
    db.add(reg)
    await db.flush()
    return reg.id


async def _agent(client) -> dict:
    token = (await (await client.post("/api/gpu/token/rotate")).get_json())["token"]
    return {"Authorization": f"Bearer {token}"}


async def _lease(client, hdr, tasks, n: int = 8) -> list[dict]:
    resp = await client.post(
        "/api/gpu/jobs/lease",
        json={"agent_id": "a1", "batch_size": n, "tasks": tasks}, headers=hdr,
    )
    return (await resp.get_json())["jobs"]


@pytest.mark.asyncio
async def test_a_heads_job_leases_its_head_boxes_and_stores_head_regions(client, db):
    img = await _img(db, "h1" * 32)
    head = await _region(db, img.id, "concept", "booru:head")
    cat = await _region(db, img.id, "concept", "booru:hcat", (0.6, 0.1, 0.2, 0.2))
    await _region(db, img.id, "concept", "booru:bust")
    figure = await _region(db, img.id, "figure", "person-n", ccip=VEC)
    old_head = await _region(db, img.id, "head", "booru:head", ccip=VEC)
    await GpuJobService(db).enqueue(img.id, "heads")
    await db.commit()
    hdr = await _agent(client)

    job = (await _lease(client, hdr, ["heads"]))[0]
    assert job["task"] == "heads"
    assert job["heads"] == [
        {"region_id": head, "bbox": [0.2, 0.1, 0.2, 0.2], "label": "head"},
        {"region_id": cat, "bbox": [0.6, 0.1, 0.2, 0.2], "label": "hcat"},
    ]

    resp = await client.post("/api/gpu/jobs/submit_heads", json={
        "agent_id": "a1", "job_id": job["job_id"], "heads": [
            {"bbox": [0.2, 0.1, 0.2, 0.2], "label": "head",
             "ccip_embedding": VEC, "embedding_version": "ccip-test"},
            {"bbox": [0.6, 0.1, 0.2, 0.2], "label": "hcat", "ccip_embedding": VEC},
            # A vector of the wrong size is dropped, and so is a label that
            # is not a head.
            {"bbox": [0.6, 0.1, 0.2, 0.2], "label": "hcat", "ccip_embedding": [0.1] * 10},
            {"bbox": [0.6, 0.1, 0.2, 0.2], "label": "bust", "ccip_embedding": VEC},
        ],
    }, headers=hdr)
    assert resp.status_code == 200
    assert (await resp.get_json())["stored"] == 2

    rows = (await db.execute(
        select(ImageRegion).where(ImageRegion.image_record_id == img.id)
        .order_by(ImageRegion.id)
    )).scalars().all()
    heads = [(r.detector_version, r.embedding_version) for r in rows if r.kind == "head"]
    assert heads == [("booru:head", "ccip-test"), ("booru:hcat", None)]
    ids = {r.id for r in rows}
    assert {head, cat, figure} <= ids and old_head not in ids
    st = await (await client.get("/api/gpu/status")).get_json()
    assert st["done"] == 1 and st["leased"] == 0


@pytest.mark.asyncio
async def test_an_agent_that_names_the_list_probes_is_read_the_same_way(client, db):
    img = await _img(db, "h2" * 32)
    await _region(db, img.id, "concept", "booru:head")
    await GpuJobService(db).enqueue(img.id, "heads")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr, ["heads"]))[0]

    resp = await client.post("/api/gpu/jobs/submit_heads", json={
        "agent_id": "a1", "job_id": job["job_id"], "probes": [
            {"region_id": 1, "bbox": [0.2, 0.1, 0.2, 0.2], "label": "head",
             "ccip_embedding": VEC},
        ],
    }, headers=hdr)
    assert (await resp.get_json())["stored"] == 1


@pytest.mark.asyncio
async def test_an_agent_that_does_not_run_an_opt_in_task_never_gets_its_jobs(client, db):
    heads_img = await _img(db, "h3" * 32)
    names_img = await _img(db, "h4" * 32)
    ccip_img = await _img(db, "h5" * 32)
    await GpuJobService(db).enqueue(heads_img.id, "heads")
    await GpuJobService(db).enqueue(names_img.id, "names")
    await GpuJobService(db).enqueue(ccip_img.id, "ccip")
    await db.commit()
    hdr = await _agent(client)

    assert [j["task"] for j in await _lease(client, hdr, [])] == ["ccip"]
    assert [j["task"] for j in await _lease(client, hdr, ["names"])] == ["names"]
    assert [j["task"] for j in await _lease(client, hdr, ["names", "heads"])] == ["heads"]


@pytest.mark.asyncio
async def test_a_heads_job_sent_as_regions_leaves_the_pictures_regions_alone(client, db):
    img = await _img(db, "h6" * 32)
    head = await _region(db, img.id, "concept", "booru:head")
    await GpuJobService(db).enqueue(img.id, "heads")
    await db.commit()
    hdr = await _agent(client)
    job = (await _lease(client, hdr, ["heads"]))[0]

    resp = await client.post("/api/gpu/jobs/submit", json={
        "agent_id": "a1", "job_id": job["job_id"], "regions": [],
        "replace_kinds": ["figure", "face", "head", "concept", "panel"],
    }, headers=hdr)
    assert resp.status_code == 400

    left = (await db.execute(
        select(ImageRegion.id).where(ImageRegion.image_record_id == img.id)
    )).scalars().all()
    assert left == [head]


@pytest.mark.asyncio
async def test_enqueue_queues_still_pictures_with_a_head_box_and_no_head_once(db):
    boxed = await _img(db, "h7" * 32)
    await _region(db, boxed.id, "concept", "booru:hfox")
    no_box = await _img(db, "h8" * 32)
    await _region(db, no_box.id, "concept", "booru:bust")
    embedded = await _img(db, "h9" * 32)
    await _region(db, embedded.id, "concept", "booru:head")
    await _region(db, embedded.id, "head", "booru:head", ccip=VEC)
    video = await _img(db, "hb" * 32, mime="video/mp4")
    await _region(db, video.id, "concept", "booru:head")
    await db.flush()

    await db.execute(enqueue_statement())
    await db.execute(enqueue_statement())
    queued = (await db.execute(
        select(GpuJob.image_record_id).where(GpuJob.task == "heads")
    )).scalars().all()
    assert queued == [boxed.id]
