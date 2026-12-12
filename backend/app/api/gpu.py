"""GPU-job API: the HTTP surface the desktop agent pulls work from.

The agent stays HTTP-only — it leases jobs, fetches image pixels via the normal
FC image URLs, and submits embeddings/regions back, all over this API. Redis and
Postgres are never exposed. The agent endpoints are gated by a bearer token
(Authorization: Bearer <token>) stored in AppSetting; the admin endpoints
(token / backfill / status) ride the browser session like the rest of FC's
homelab admin.
"""

import secrets

from quart import Blueprint, jsonify, request
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..extensions import get_session
from ..locations import CONTENT_ROOT
from ..models import AppSetting, GpuJob, ImageRecord, ImportSettings, MLSettings
from ..services.gallery_service import WITHOUT_EMBEDDING, image_url, thumbnail_url
from ..services.ml.gpu_jobs import FAMILIES, OPT_IN_TASKS, GpuJobService, error_dedupe_statements
from ..services.ml.gpu_triage import classify_reason, recover_defective_image
from ..services.ml.head_crops import HEADS_TASK, heads_for, replace_head_regions
from ..services.ml.name_guesses import (
    NAME_MODELS,
    NAME_SCOPES,
    NAMES_TASK,
    figures_for,
    replace_guesses,
)
from ..services.ml.picture_text import (
    PPOCR,
    READER_OF_TASK,
    READERS,
    TEXT_JA_TASK,
    boxes_for,
    store_text,
    text_progress,
)
from ..services.ml.regions import RegionService
from ..services.service_roster import touch_service
from ..services.variant_fold import translation_needs_now

gpu_bp = Blueprint("gpu", __name__, url_prefix="/api/gpu")

# Same container mount the maintenance tasks use (tasks/admin.py) — recovery
# deletes the defective original + thumbnail under it.

_TOKEN_KEY = "gpu_agent_token"


def _bearer() -> str | None:
    h = request.headers.get("Authorization", "")
    return h[7:].strip() if h.startswith("Bearer ") else None


async def _agent_authed(session) -> bool:
    supplied = _bearer()
    if not supplied:
        return False
    stored = (
        await session.execute(
            select(AppSetting.value).where(AppSetting.key == _TOKEN_KEY)
        )
    ).scalar_one_or_none()
    return stored is not None and secrets.compare_digest(supplied, stored)


# --- Admin (browser): token + backfill + status -------------------------

@gpu_bp.route("/token", methods=["GET"])
async def get_token():
    async with get_session() as session:
        tok = (
            await session.execute(
                select(AppSetting.value).where(AppSetting.key == _TOKEN_KEY)
            )
        ).scalar_one_or_none()
    return jsonify({"token": tok, "configured": tok is not None})


@gpu_bp.route("/token/rotate", methods=["POST"])
async def rotate_token():
    token = secrets.token_urlsafe(32)
    async with get_session() as session:
        await session.execute(
            pg_insert(AppSetting)
            .values(key=_TOKEN_KEY, value=token)
            .on_conflict_do_update(index_elements=["key"], set_={"value": token})
        )
        await session.commit()
    return jsonify({"token": token})


@gpu_bp.route("/status", methods=["GET"])
async def status():
    async with get_session() as session:
        rows = (
            await session.execute(
                select(GpuJob.status, func.count()).group_by(GpuJob.status)
            )
        ).all()
    counts = dict(rows)
    return jsonify({
        "pending": counts.get("pending", 0),
        "leased": counts.get("leased", 0),
        "done": counts.get("done", 0),
        "error": counts.get("error", 0),
    })


@gpu_bp.route("/backfill", methods=["POST"])
async def backfill():
    """Enqueue a job for every image that doesn't already have one for `task`."""
    body = await request.get_json(silent=True) or {}
    task = str(body.get("task") or "ccip")
    from ..tasks.gpu_queue import enqueue_gpu_backfill

    r = enqueue_gpu_backfill.delay(task)
    return jsonify({"celery_task_id": r.id, "task": task}), 202


@gpu_bp.route("/reprocess", methods=["POST"])
async def reprocess():
    """Reset every done/error job of `task` back to pending so the agent re-runs
    the WHOLE library under the current pipeline (e.g. after adding crop
    detectors). Heavy — the back-catalogue is otherwise skipped by the backfills."""
    body = await request.get_json(silent=True) or {}
    task = str(body.get("task") or "ccip")
    from ..tasks.gpu_queue import reprocess_gpu_jobs

    r = reprocess_gpu_jobs.delay(task)
    return jsonify({"celery_task_id": r.id, "task": task}), 202


@gpu_bp.route("/retry_errors", methods=["POST"])
async def retry_errors():
    """Requeue every ERRORED job (all task types) back to pending — the scoped
    recovery after an agent-side fix (e.g. the short-video sampler), where
    /reprocess would needlessly re-run the whole done library too. Attempts and
    the stored error reset so each job gets its full retry budget under the
    fixed pipeline. Stale tombstones are pruned FIRST (loop-era duplicates and
    rows a later success made moot — the same statements the backfills run), so
    one failing file requeues as ONE job, never a fan-out of duplicates. Small
    row count (errors only) → inline statements; the response carries the
    counts for the UI toast. Triage-confirmed defects are NOT requeued (see
    the WHERE below) — they stay on the recovery surface."""
    async with get_session() as session:
        pruned = 0
        for stmt in error_dedupe_statements():
            pruned += (await session.execute(stmt)).rowcount or 0
        res = await session.execute(
            update(GpuJob)
            .where(
                GpuJob.status == "error",
                # Triage-confirmed DEFECTS stay errored: the integrity probe
                # already proved the FILE is bad, so re-running the job just
                # burns agent time re-minting the same tombstone — those go
                # through /errors/<id>/recover instead.
                or_(GpuJob.triage_status.is_(None),
                    GpuJob.triage_status != "defect"),
            )
            .values(
                status="pending", attempts=0, error=None, lease_token=None,
                leased_at=None, lease_expires_at=None, triage_status=None,
                updated_at=func.now(),
            )
        )
        kept = (
            await session.execute(
                select(func.count()).select_from(GpuJob)
                .where(GpuJob.status == "error")
            )
        ).scalar_one()
        await session.commit()
    return jsonify({
        "requeued": res.rowcount or 0, "pruned": pruned, "defects_kept": kept,
    })


# --- Failure triage + recovery ------------------------------------

@gpu_bp.route("/errors", methods=["GET"])
async def errors():
    """The triage view of the error tombstones: every errored job joined with
    its image's integrity verdict, bucketed by reason for the overview. The
    probe sweep (triage_gpu_errors, 15-min beat) fills triage_status; 'defect'
    rows are the recovery surface's list."""
    async with get_session() as session:
        rows = (
            await session.execute(
                select(
                    GpuJob.id, GpuJob.image_record_id, GpuJob.task,
                    GpuJob.error, GpuJob.triage_status, GpuJob.updated_at,
                    ImageRecord.integrity_status, ImageRecord.mime,
                    ImageRecord.path, ImageRecord.thumbnail_path, ImageRecord.sha256,
                )
                .join(ImageRecord, ImageRecord.id == GpuJob.image_record_id)
                .where(GpuJob.status == "error")
                .order_by(GpuJob.updated_at.desc())
                .limit(500)
            )
        ).all()
        total = (
            await session.execute(
                select(func.count()).select_from(GpuJob)
                .where(GpuJob.status == "error")
            )
        ).scalar_one()
    by_class: dict[str, int] = {}
    triage = {"defect": 0, "file_ok": 0, "unclassified": 0}
    items = []
    for r in rows:
        cls = classify_reason(r.error)
        by_class[cls] = by_class.get(cls, 0) + 1
        bucket = r.triage_status or "unclassified"
        triage[bucket] = triage.get(bucket, 0) + 1
        items.append({
            "job_id": r.id,
            "image_id": r.image_record_id,
            "task": r.task,
            "error": r.error,
            "reason_class": cls,
            "triage_status": r.triage_status,
            "integrity_status": r.integrity_status,
            "mime": r.mime,
            "image_url": image_url(r.path),
            "thumbnail_url": (
                thumbnail_url(r.thumbnail_path, r.sha256, r.mime) if r.thumbnail_path else None
            ),
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        })
    return jsonify({
        "total": total, "by_class": by_class, "triage": triage, "items": items,
    })


@gpu_bp.route("/errors/triage", methods=["POST"])
async def errors_triage():
    """Run the probe sweep NOW (the card's button) instead of waiting out the
    15-minute beat cadence."""
    from ..tasks.maintenance import triage_gpu_errors

    r = triage_gpu_errors.delay()
    return jsonify({"celery_task_id": r.id}), 202


@gpu_bp.route("/errors/<int:image_id>/recover", methods=["POST"])
async def errors_recover(image_id: int):
    """Remove a defect-triaged original: delete the bad copy and its record. A
    good copy comes back by fetching it again in the downloader."""
    async with get_session() as session:
        result = await session.run_sync(
            lambda s: recover_defective_image(
                s, image_id, content_root=CONTENT_ROOT,
            )
        )
    return jsonify(result)


# --- Agent (bearer token): lease / submit / heartbeat / fail ------------


def _accel_detail(body: dict) -> dict:
    """The agent's own report of which runtime got the GPU, kept on its roster
    row so the System view can call a CPU-bound agent degraded.

    Only a dict of {runtime: {device, error?}} is kept, and each value is
    reduced to those two short strings: this is written on every lease, by a
    client the server does not control. An agent that sends nothing (an
    older build) simply has no `accel`, which reads as not-yet-reported.
    """
    raw = body.get("accel")
    if not isinstance(raw, dict):
        return {}
    accel = {}
    for name, entry in list(raw.items())[:4]:
        if not isinstance(entry, dict):
            continue
        clean = {"device": str(entry.get("device") or "")[:16]}
        if entry.get("error"):
            clean["error"] = str(entry["error"])[:200]
        accel[str(name)[:16]] = clean
    return {"accel": accel} if accel else {}


def _vram_detail(body: dict) -> dict:
    """The agent's VRAM guard, kept on its roster row so the System view can
    say the agent paused to give the GPU back to its computer's own apps.

    Reduced to a bool, two numbers, a short reason and the job families the
    agent skips on this card (with why): written on every lease
    and heartbeat, by a client the server does not control. An agent that
    sends nothing (an older build, or a guard that has not looked yet) has no
    `vram`."""
    raw = body.get("vram")
    if not isinstance(raw, dict):
        return {}

    def number(key):
        value = raw.get(key)
        return round(value) if isinstance(value, int | float) else None

    clean = {
        "paused": raw.get("paused") is True,
        "free_mb": number("free_mb"),
        "reserve_mb": number("reserve_mb"),
    }
    if raw.get("reason"):
        clean["reason"] = str(raw["reason"])[:240]
    skipped = raw.get("skipped")
    if isinstance(skipped, dict) and skipped:
        clean["skipped"] = {
            str(family)[:16]: str(why)[:240] for family, why in list(skipped.items())[:4]
        }
    return {"vram": clean}

@gpu_bp.route("/jobs/lease", methods=["POST"])
async def lease():
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    try:
        batch = min(max(int(body.get("batch_size", 8)), 1), 64)
    except (TypeError, ValueError):
        batch = 8
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        # The opt-in tasks this agent build runs; an older build sends none.
        tasks = [t for t in (body.get("tasks") or []) if isinstance(t, str)]
        # One family of tasks per batch, for an agent that keeps one set of
        # models loaded at a time; an older build sends none.
        family = body.get("family") if body.get("family") in FAMILIES else None
        jobs = await GpuJobService(session).lease(
            agent_id, batch_size=batch, tasks=tasks, family=family,
        )
        # The agent cannot be polled — it is HTTP-only and pulls from here, so
        # web never dials it. A lease IS the check-in, and before the service roster
        # it was thrown away: an agent sitting idle with nothing to lease left
        # no trace at all and was indistinguishable from one switched off a
        # week ago. Recorded on the call that was already happening.
        await touch_service(
            session,
            key=f"agent:{agent_id}",
            kind="agent",
            display_name="GPU agent" if agent_id == "agent" else f"GPU agent ({agent_id})",
            details={
                "agent_id": agent_id, "last_call": "lease", "leased": len(jobs),
                **_accel_detail(body), **_vram_detail(body),
            },
        )
        ml = await MLSettings.load(session)
        # image rows for url/mime in one shot
        ids = [j.image_record_id for j in jobs]
        imgs = {
            i.id: i for i in (
                await session.execute(
                    select(ImageRecord).options(WITHOUT_EMBEDDING)
                    .where(ImageRecord.id.in_(ids))
                )
            ).scalars()
        } if ids else {}
        # A names job tags each figure the ccip pass found, so it carries
        # their boxes.
        figures = await figures_for(
            session, [j.image_record_id for j in jobs if j.task == NAMES_TASK],
        )
        # A heads job embeds each head box the region pass found.
        heads = await heads_for(
            session, [j.image_record_id for j in jobs if j.task == HEADS_TASK],
        )
        # A Japanese re-read reads the lines PP-OCRv5 found, so it carries
        # their boxes.
        boxes = await boxes_for(
            session, [j.image_record_id for j in jobs if j.task == TEXT_JA_TASK],
        )
        await session.commit()
        # Crop-proposer config, announced FROM THE SETTING like embed_model_name:
        # the agent builds its detectors from this, rebuilding live when
        # it changes — so tuning is a DB/UI edit, never an agent restart. Same
        # block for every job in the batch (it's global), built once. An enabled
        # toggle off is carried through so the agent skips that proposer.
        detectors = {
            "person": {
                "enabled": ml.detector_person_enabled,
                "weights": ml.detector_person_weights,
                "conf": ml.detector_person_conf,
            },
            "anatomy": {
                "enabled": ml.detector_anatomy_enabled,
                "weights": ml.detector_anatomy_weights,
                "conf": ml.detector_anatomy_conf,
            },
            "panel": {
                "enabled": ml.detector_panel_enabled,
                "weights": ml.detector_panel_weights,
                "conf": ml.detector_panel_conf,
            },
            "max_figures": ml.detector_max_figures,
            "max_components": ml.detector_max_components,
            "max_panels": ml.detector_max_panels,
            "max_regions": ml.detector_max_regions,
            "dedupe_iou": ml.detector_dedupe_iou,
        }
        out = []
        for j in jobs:
            img = imgs.get(j.image_record_id)
            if img is None:
                continue
            # What an opt-in task needs beyond the picture itself.
            extra = {}
            if j.task == NAMES_TASK:
                extra = {
                    "figures": figures.get(j.image_record_id, []),
                    "name_models": list(NAME_MODELS),
                }
            elif j.task == HEADS_TASK:
                extra = {"heads": heads.get(j.image_record_id, [])}
            elif j.task == TEXT_JA_TASK:
                extra = {"boxes": boxes.get(j.image_record_id, [])}
            out.append({
                **extra,
                "job_id": j.id,
                "image_id": j.image_record_id,
                "task": j.task,
                "mime": img.mime,
                "image_url": image_url(img.path),
                # For video/animated: the agent samples at this cadence.
                "frame_interval_seconds": ml.video_frame_interval_seconds,
                "max_frames": ml.video_max_frames,
                # The embedding model the agent must use for concept crops + the
                # whole-image 'embed' task, so its vectors land in the SAME space
                # the heads trained in. Server-announced FROM THE SETTING → the
                # agent stays model-agnostic; an operator swap is a setting + a
                # re-embed, never an agent change.
                "embed_model_name": ml.embedder_model_name,
                "embed_version": ml.embedder_model_version,
                "detectors": detectors,
            })
    return jsonify({"jobs": out})


@gpu_bp.route("/jobs/heartbeat", methods=["POST"])
async def heartbeat():
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_ids = [int(x) for x in (body.get("job_ids") or [])]
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        n = await GpuJobService(session).heartbeat(agent_id, job_ids)
        await touch_service(
            session,
            key=f"agent:{agent_id}",
            kind="agent",
            display_name="GPU agent" if agent_id == "agent" else f"GPU agent ({agent_id})",
            details={
                "agent_id": agent_id, "last_call": "heartbeat", "extended": n,
                **_accel_detail(body), **_vram_detail(body),
            },
        )
        await session.commit()
    return jsonify({"extended": n})


@gpu_bp.route("/jobs/submit", methods=["POST"])
async def submit():
    """Store a job's regions + close it. regions: [{kind, bbox:[x,y,w,h],
    frame_time?, score?, *_version?, ccip_embedding?, siglip_embedding?}].
    replace_kinds defaults to the kinds present in the submitted regions."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    regions = body.get("regions") or []
    if job_id is None:
        return jsonify({"error": "job_id required"}), 400
    kinds = body.get("replace_kinds") or sorted({r["kind"] for r in regions})
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        job = await session.get(GpuJob, int(job_id))
        if job is None or job.status != "leased" or job.lease_token != agent_id:
            return jsonify({"error": "lease_invalid"}), 409
        if job.task in OPT_IN_TASKS:
            # An agent build that predates the task runs it as a region pass
            # with nothing switched on, and would replace the picture's regions
            # with nothing. Refusing leaves them alone and fails the job.
            return jsonify({"error": f"a {job.task!r} job does not submit regions"}), 400
        if kinds:
            await RegionService(session).replace_regions(
                job.image_record_id, kinds, regions
            )
        await GpuJobService(session).complete(agent_id, int(job_id))
        await session.commit()
    return jsonify({"ok": True, "stored": len(regions)})


@gpu_bp.route("/jobs/submit_embedding", methods=["POST"])
async def submit_embedding():
    """Store a whole-image SigLIP embedding (the 'embed' task) on image_record +
    close the job. Body: {agent_id, job_id, embedding:[...], embedding_version}.
    This is how the GPU agent re-embeds the library under a new model —
    much faster than the CPU ml-worker at higher resolutions."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    embedding = body.get("embedding")
    version = body.get("embedding_version")
    if job_id is None or not embedding or not version:
        return jsonify({"error": "job_id, embedding, embedding_version required"}), 400
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        job = await session.get(GpuJob, int(job_id))
        if job is None or job.status != "leased" or job.lease_token != agent_id:
            return jsonify({"error": "lease_invalid"}), 409
        img = await session.get(ImageRecord, job.image_record_id)
        if img is not None:
            img.siglip_embedding = embedding
            img.siglip_model_version = version
        await GpuJobService(session).complete(agent_id, int(job_id))
        await session.commit()
    return jsonify({"ok": True})


@gpu_bp.route("/jobs/submit_names", methods=["POST"])
async def submit_names():
    """Store a 'names' job's guesses and close it. Body: {agent_id, job_id,
    models:[...], guesses:[{model, name, category, score, region_id?, bbox?}]}.
    Each listed model's earlier guesses for the picture are replaced, so a
    model that found nothing this time clears what it guessed before."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    guesses = body.get("guesses") or []
    models = body.get("models") or []
    if job_id is None or not isinstance(guesses, list) or not isinstance(models, list):
        return jsonify({"error": "job_id, models and guesses required"}), 400
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        job = await session.get(GpuJob, int(job_id))
        if job is None or job.status != "leased" or job.lease_token != agent_id:
            return jsonify({"error": "lease_invalid"}), 409
        stored = await replace_guesses(session, job.image_record_id, models, guesses)
        await GpuJobService(session).complete(agent_id, int(job_id))
        await session.commit()
    return jsonify({"ok": True, "stored": stored})


@gpu_bp.route("/names/enqueue", methods=["POST"])
async def names_enqueue():
    """Queue name guessing for a scope of pictures: 'tagged' (pictures with a
    character tag you applied or confirmed) or 'untagged' (no character tag)."""
    body = await request.get_json(silent=True) or {}
    scope = str(body.get("scope") or "tagged")
    if scope not in NAME_SCOPES:
        return jsonify({"error": f"scope must be one of {', '.join(NAME_SCOPES)}"}), 400
    from ..tasks.gpu_queue import enqueue_name_guesses

    r = enqueue_name_guesses.delay(scope)
    return jsonify({"celery_task_id": r.id, "scope": scope}), 202


@gpu_bp.route("/jobs/submit_text", methods=["POST"])
async def submit_text():
    """Store a 'text' or 'text_ja' job's lines and close it. Body: {agent_id,
    job_id, reader?, model, seconds?, lines:[{text, score?, box:[[x,y] x4]}]},
    with each box corner as fractions of the picture's width and height. The
    reader must be the job's own: 'ppocr' for 'text', 'manga-ocr' for
    'text_ja'. The reader's earlier text for the picture is replaced; an empty
    list records that it found no words."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    lines = body.get("lines")
    model = str(body.get("model") or "").strip()
    reader = str(body.get("reader") or PPOCR)
    if job_id is None or not isinstance(lines, list) or not model:
        return jsonify({"error": "job_id, model and lines required"}), 400
    if reader not in READERS:
        return jsonify({"error": f"reader must be one of {', '.join(READERS)}"}), 400
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        job = await session.get(GpuJob, int(job_id))
        if job is None or job.status != "leased" or job.lease_token != agent_id:
            return jsonify({"error": "lease_invalid"}), 409
        if READER_OF_TASK.get(job.task) != reader:
            return jsonify({"error": f"a {job.task} job is not read by {reader}"}), 400
        stored = await store_text(
            session, job.image_record_id, reader, model, lines, body.get("seconds"),
        )
        await GpuJobService(session).complete(agent_id, int(job_id))
        await session.commit()
    return jsonify({"ok": True, "stored": stored})


@gpu_bp.route("/text/status", methods=["GET"])
async def text_status():
    """Progress of reading the text in pictures: the text jobs by status, how
    many pictures have been read (and how many of those had words), the
    languages Interpreter has named, whether Interpreter is set up to name
    them (translation on, with an address), and Interpreter's own reading of
    the pictures (read, not read, waiting)."""
    async with get_session() as session:
        progress = await text_progress(session)
        cfg = await ImportSettings.load(session)
    progress["interpreter"] = bool(
        cfg.translation_enabled and cfg.interpreter_base_url.strip()
    )
    # Reading pictures with the translation service needs only its address.
    progress["interpreter_address"] = bool(cfg.interpreter_base_url.strip())
    return jsonify(progress)


@gpu_bp.route("/text/translation_needs", methods=["GET"])
async def text_translation_needs():
    """How many read pages would need a translation for you to read them: no
    copy of the page is in a preferred language. Response: {needed,
    needed_by_language: [{language, pages}], covered, unsure, preferred}."""
    async with get_session() as session:
        return jsonify(await translation_needs_now(session))


@gpu_bp.route("/jobs/submit_heads", methods=["POST"])
async def submit_heads():
    """Store a 'heads' job's head embeddings as the picture's head regions and
    close the job. Body: {agent_id, job_id, heads:[{bbox, label, ccip_embedding,
    embedding_version?}]}; an agent that names the list `probes` is read the
    same way. The picture's earlier head regions are replaced."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    heads = body.get("heads", body.get("probes"))
    if job_id is None or not isinstance(heads, list):
        return jsonify({"error": "job_id and heads required"}), 400
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        job = await session.get(GpuJob, int(job_id))
        if job is None or job.status != "leased" or job.lease_token != agent_id:
            return jsonify({"error": "lease_invalid"}), 409
        stored = await replace_head_regions(session, job.image_record_id, heads)
        await GpuJobService(session).complete(agent_id, int(job_id))
        await session.commit()
    return jsonify({"ok": True, "stored": stored})


@gpu_bp.route("/heads/enqueue", methods=["POST"])
async def heads_enqueue():
    """Queue head embedding for every still picture with a head box and no
    head region yet."""
    from ..tasks.gpu_queue import enqueue_head_crops

    r = enqueue_head_crops.delay()
    return jsonify({"celery_task_id": r.id}), 202


@gpu_bp.route("/jobs/fail", methods=["POST"])
async def fail():
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_id = body.get("job_id")
    if job_id is None:
        return jsonify({"error": "job_id required"}), 400
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        ok = await GpuJobService(session).fail(
            agent_id, int(job_id), str(body.get("error") or "")
        )
        await session.commit()
    return jsonify({"ok": ok})


@gpu_bp.route("/jobs/release", methods=["POST"])
async def release():
    """Graceful stop: the agent hands its still-leased jobs back to pending so
    they're picked up immediately instead of waiting out the lease."""
    body = await request.get_json(silent=True) or {}
    agent_id = str(body.get("agent_id") or "agent")
    job_ids = [int(x) for x in (body.get("job_ids") or [])]
    async with get_session() as session:
        if not await _agent_authed(session):
            return jsonify({"error": "unauthorized"}), 401
        n = await GpuJobService(session).release(agent_id, job_ids)
        await session.commit()
    return jsonify({"released": n})
