"""Settings API: import filters, system stats."""

import asyncio

from quart import Blueprint, jsonify, request
from sqlalchemy import func, or_, select

from ..extensions import get_session
from ..models import (
    Artist,
    ImageRecord,
    ImportBatch,
    ImportSettings,
    ImportTask,
    Post,
    Tag,
    TaskRun,
)
from ..services import interpreter_client as ic

settings_bp = Blueprint("settings", __name__, url_prefix="/api")


_EDITABLE_FIELDS = (
    "min_width",
    "min_height",
    "skip_transparent",
    "transparency_threshold",
    "skip_single_color",
    "single_color_threshold",
    "single_color_tolerance",
    "phash_threshold",
    "series_suggest_enabled",
    "series_suggest_threshold",
    "series_autojoin_enabled",
    "series_show_locked_pages",
    "translation_enabled",
    "interpreter_base_url",
    "translation_target_lang",
    "translation_min_confidence",
    "preferred_languages",
    "wip_title_tagging_enabled",
    "import_scan_path",
    "import_watch_enabled",
    "import_cleanup_enabled",
    "import_cleanup_days",
    "share_max_mb",
)

@settings_bp.route("/settings/import", methods=["GET"])
async def get_import_settings():
    async with get_session() as session:
        row = await ImportSettings.load(session)
    # Table-driven off _EDITABLE_FIELDS (which PATCH also writes) so a new field
    # can't be silently absent from GET.
    return jsonify({f: getattr(row, f) for f in _EDITABLE_FIELDS})


@settings_bp.route("/settings/import", methods=["PATCH"])
async def update_import_settings():
    body = await request.get_json()
    if not isinstance(body, dict):
        return jsonify({"error": "body must be a JSON object"}), 400

    if "phash_threshold" in body and (
        not isinstance(body["phash_threshold"], int)
        or isinstance(body["phash_threshold"], bool)
        or body["phash_threshold"] < 0
    ):
        return jsonify(
            {"error": "phash_threshold must be a non-negative integer"}
        ), 400

    for key in ("series_suggest_enabled", "series_autojoin_enabled", "series_show_locked_pages"):
        if key in body and not isinstance(body[key], bool):
            return jsonify({"error": f"{key} must be a boolean"}), 400
    # Translation: base URL may be empty (feature off until set — no
    # default host; the operator points it at their own Interpreter proxy).
    if "translation_enabled" in body and not isinstance(
        body["translation_enabled"], bool
    ):
        return jsonify({"error": "translation_enabled must be a boolean"}), 400
    for key in ("interpreter_base_url", "translation_target_lang"):
        if key in body and not isinstance(body[key], str):
            return jsonify({"error": f"{key} must be a string"}), 400
    # Acceptance floor: latin-script translations below this
    # Interpreter confidence are kept as the original.
    if "translation_min_confidence" in body:
        v = body["translation_min_confidence"]
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v > 1:
            return jsonify(
                {"error": "translation_min_confidence must be a number in [0, 1]"}
            ), 400
    if "preferred_languages" in body:
        langs = _preferred_languages(body["preferred_languages"])
        if langs is None:
            return jsonify({"error": (
                "preferred_languages must be a list of up to "
                f"{_MAX_PREFERRED_LANGUAGES} language codes such as \"en\" or \"ja\""
            )}), 400
        body["preferred_languages"] = langs
    if "series_suggest_threshold" in body:
        v = body["series_suggest_threshold"]
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v > 1:
            return jsonify(
                {"error": "series_suggest_threshold must be a number in [0, 1]"}
            ), 400
    if "wip_title_tagging_enabled" in body and not isinstance(
        body["wip_title_tagging_enabled"], bool
    ):
        return jsonify(
            {"error": "wip_title_tagging_enabled must be a boolean"}
        ), 400
    if "import_watch_enabled" in body and not isinstance(
        body["import_watch_enabled"], bool
    ):
        return jsonify({"error": "import_watch_enabled must be a boolean"}), 400
    if "import_cleanup_enabled" in body and not isinstance(
        body["import_cleanup_enabled"], bool
    ):
        return jsonify({"error": "import_cleanup_enabled must be a boolean"}), 400
    if "import_cleanup_days" in body:
        v = body["import_cleanup_days"]
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 365:
            return jsonify(
                {"error": "import_cleanup_days must be a whole number from 1 to 365"}
            ), 400
    if "share_max_mb" in body:
        v = body["share_max_mb"]
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 500:
            return jsonify(
                {"error": "share_max_mb must be a whole number from 1 to 500"}
            ), 400
    if "import_scan_path" in body:
        v = body["import_scan_path"]
        if not isinstance(v, str) or not v.strip().startswith("/"):
            return jsonify(
                {"error": "import_scan_path must be an absolute path inside the container"}
            ), 400
        body["import_scan_path"] = v.strip().rstrip("/") or "/"

    async with get_session() as session:
        row = await ImportSettings.load(session)
        languages_were = list(row.preferred_languages or [])
        for field in _EDITABLE_FIELDS:
            if field in body:
                setattr(row, field, body[field])
        await session.commit()

    if "preferred_languages" in body and body["preferred_languages"] != languages_were:
        # The fold picks which copy leads each stack: run it now, so the
        # gallery follows the new order without waiting for the hourly pass.
        from ..tasks.admin import fold_variants_task
        fold_variants_task.delay()

    return await get_import_settings()


_MAX_PREFERRED_LANGUAGES = 10


def _preferred_languages(value) -> list[str] | None:
    """The submitted list as stored: each code's primary subtag, lower-cased,
    first occurrence kept. None when it is not a list of language codes."""
    if not isinstance(value, list) or len(value) > _MAX_PREFERRED_LANGUAGES:
        return None
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return None
        code = ic.primary_language(item)
        if not (2 <= len(code) <= 3 and code.isascii() and code.isalpha()):
            return None
        if code not in out:
            out.append(code)
    return out


@settings_bp.route("/settings/wip-title/scan", methods=["POST"])
async def wip_title_scan():
    """Enqueue the back-catalogue WIP-title scan (the Settings button):
    apply the `wip` system tag to EXISTING posts whose title declares
    work-in-progress. New imports are tagged live by the importer; this catches
    the existing library. Returns the Celery task id (202)."""
    from ..tasks.maintenance import backfill_wip_title_tags

    r = backfill_wip_title_tags.delay()
    return jsonify({"celery_task_id": r.id}), 202


@settings_bp.route("/system/stats", methods=["GET"])
async def system_stats():
    async with get_session() as session:
        total_images = (await session.execute(select(func.count(ImageRecord.id)))).scalar_one()
        total_tags = (await session.execute(select(func.count(Tag.id)))).scalar_one()
        storage_bytes = (
            (await session.execute(select(func.coalesce(func.sum(ImageRecord.size_bytes), 0)))).scalar_one()
        )
        artist_count = (await session.execute(select(func.count(Artist.id)))).scalar_one()

        # Task counts grouped by status
        status_rows = (
            await session.execute(
                select(ImportTask.status, func.count(ImportTask.id)).group_by(ImportTask.status)
            )
        ).all()
        status_counts = {row[0]: row[1] for row in status_rows}

        # Integrity counts.
        integrity_rows = (
            await session.execute(
                select(
                    ImageRecord.integrity_status,
                    func.count(ImageRecord.id),
                ).group_by(ImageRecord.integrity_status)
            )
        ).all()
        integrity_counts = {row[0]: row[1] for row in integrity_rows}

        # Active batch = running batch that still has outstanding work.
        # Plain "most recent running" picks a freshly-created scan that
        # enqueued zero new files and hides the older batch that's
        # actually being processed; the EXISTS clause filters those
        # empty batches out.
        active_batch_row = (
            await session.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.status == "running",
                    select(ImportTask.id)
                    .where(
                        ImportTask.batch_id == ImportBatch.id,
                        ImportTask.status.in_(["pending", "queued", "processing"]),
                    )
                    .exists(),
                )
                .order_by(ImportBatch.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        active_batch = None
        if active_batch_row:
            active_batch = {
                "id": active_batch_row.id,
                "source_path": active_batch_row.source_path,
                "started_at": active_batch_row.started_at.isoformat(),
                "total_files": active_batch_row.total_files,
                "imported": active_batch_row.imported,
                "skipped": active_batch_row.skipped,
                "failed": active_batch_row.failed,
            }

    return jsonify({
        "total_images": total_images,
        "total_tags": total_tags,
        "storage_bytes": storage_bytes,
        "artist_count": int(artist_count),
        "tasks": {
            "pending": status_counts.get("pending", 0),
            "queued": status_counts.get("queued", 0),
            "processing": status_counts.get("processing", 0),
            "complete": status_counts.get("complete", 0),
            "skipped": status_counts.get("skipped", 0),
            "failed": status_counts.get("failed", 0),
        },
        "integrity": {
            "unknown": int(integrity_counts.get("unknown", 0)),
            "ok": int(integrity_counts.get("ok", 0)),
            "corrupt": int(integrity_counts.get("corrupt", 0)),
            "failed_verification": int(
                integrity_counts.get("failed_verification", 0)
            ),
        },
        "active_batch": active_batch,
    })


# --- Translation: live status + manual "Translate now" --------------


@settings_bp.route("/settings/translation/status", methods=["GET"])
async def translation_status():
    """For the Settings card: is it on, is a URL set, is the service reachable,
    and how many posts still await translation. Health runs the sync client in a
    thread so the event loop isn't blocked."""
    translation_tasks = (
        "backend.app.tasks.translation.translate_posts",
        "backend.app.tasks.translation.retranslate_posts",
    )
    async with get_session() as session:
        cfg = await ImportSettings.load(session)
        untranslated = (await session.execute(
            select(func.count(Post.id))
            .where(Post.translated_source_lang.is_(None))
            .where(or_(
                Post.post_title.is_not(None), Post.description.is_not(None),
            ))
        )).scalar_one()
        # Live progress: is a sweep running now, and what did the last one do?
        # (run-until-done re-enqueues itself, so `active` stays true across a
        # bulk re-translate; `last_run` surfaces a completed run's outcome.)
        active = (await session.execute(
            select(func.count(TaskRun.id))
            .where(TaskRun.task_name.in_(translation_tasks))
            .where(TaskRun.status == "running")
        )).scalar_one()
        last = (await session.execute(
            select(TaskRun.task_name, TaskRun.status, TaskRun.finished_at)
            .where(TaskRun.task_name.in_(translation_tasks))
            .where(TaskRun.finished_at.is_not(None))
            .order_by(TaskRun.finished_at.desc())
            .limit(1)
        )).first()
    base_url = (cfg.interpreter_base_url or "").strip()
    healthy = await asyncio.to_thread(ic.health, base_url) if base_url else False
    return jsonify({
        "enabled": cfg.translation_enabled,
        "base_url_set": bool(base_url),
        "healthy": healthy,
        "untranslated_count": int(untranslated),
        "active": int(active) > 0,
        "last_run": {
            "task": last[0].rsplit(".", 1)[-1],
            "status": last[1],
            "finished_at": last[2].isoformat() if last[2] else None,
        } if last else None,
    })


@settings_bp.route("/settings/translation/test", methods=["POST"])
async def translation_test():
    """On-demand reachability check for a GIVEN Interpreter base URL (the Settings
    'Test connection' button) — pings /v1/health without saving, so the operator
    can verify a URL before enabling. Health runs in a thread (sync client)."""
    body = await request.get_json()
    base_url = ""
    if isinstance(body, dict):
        base_url = (body.get("base_url") or "").strip()
    healthy = await asyncio.to_thread(ic.health, base_url) if base_url else False
    return jsonify({"healthy": healthy})


@settings_bp.route("/settings/translation/probe", methods=["POST"])
async def translation_probe():
    """Diagnostic for the Settings 'Test translation' box: translate a pasted
    snippet WITHOUT saving anything, returning what Interpreter *detected*
    (language + confidence) alongside the result. Lets the operator see why a
    given string was (mis-)detected — e.g. a short English title flagged as
    another language — so a detection guard can be tuned from real numbers.
    Read-only: no post is touched. Uses the currently-saved base URL + target."""
    body = await request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    text = (body.get("text") or "").strip()
    if not text:
        return jsonify({"error": "provide text to translate"}), 400
    async with get_session() as session:
        cfg = await ImportSettings.load(session)
    base_url = (cfg.interpreter_base_url or "").strip()
    if not base_url:
        return jsonify({"error": "no translation service URL is set"}), 400
    target = (cfg.translation_target_lang or "en").strip() or "en"
    try:
        res = await asyncio.to_thread(
            ic.translate, [text], base_url=base_url, target=target,
        )
    except ic.InterpreterUnavailable as e:
        return jsonify({"error": f"Translation service unavailable: {e}"}), 503
    except ic.InterpreterBadRequest as e:
        return jsonify({"error": f"Translation service rejected the request: {e}"}), 400
    translations = res.get("translations") or []
    return jsonify({
        "target": target,
        "detected_lang": res.get("detected_lang"),
        "detected_confidence": res.get("detected_confidence"),
        "engine": res.get("engine"),
        "engine_version": res.get("engine_version"),
        "translated": translations[0] if translations else None,
    })


@settings_bp.route("/settings/translation/run", methods=["POST"])
async def translation_run():
    """Enqueue the translate sweep now (the Settings 'Translate now' button).
    Runs in drain mode — run-until-done — so one press chases the whole
    untranslated backlog to zero rather than a single 300-post chunk."""
    async with get_session() as session:
        cfg = await ImportSettings.load(session)
    if not cfg.translation_enabled or not (cfg.interpreter_base_url or "").strip():
        return jsonify(
            {"error": "translation is disabled or no base URL is set"}
        ), 400
    from ..tasks.translation import translate_posts

    r = translate_posts.delay(drain=True)
    return jsonify({"celery_task_id": r.id}), 202


@settings_bp.route("/settings/translation/retranslate", methods=["POST"])
async def translation_retranslate():
    """Re-translate stored translations after a model change. Body:
    ``{"artist_id": <int>}`` aims at one artist; ``{"all": true}`` re-runs every
    artist. ``all`` must be explicit so an empty/typo body can't wipe everything.
    Clears the scoped translations and enqueues the run-until-done retranslate
    sweep (the Interpreter cache re-translates on a changed model, is cache-fast
    otherwise). Same enabled + base-URL guard as 'Translate now'."""
    body = await request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    artist_id = body.get("artist_id")
    do_all = bool(body.get("all"))
    if artist_id is None and not do_all:
        return jsonify(
            {"error": "provide artist_id, or all=true to re-translate everything"}
        ), 400
    if artist_id is not None:
        try:
            artist_id = int(artist_id)
        except (TypeError, ValueError):
            return jsonify({"error": "artist_id must be an integer"}), 400

    async with get_session() as session:
        cfg = await ImportSettings.load(session)
    if not cfg.translation_enabled or not (cfg.interpreter_base_url or "").strip():
        return jsonify(
            {"error": "translation is disabled or no base URL is set"}
        ), 400
    from ..tasks.translation import retranslate_posts

    # artist_id wins when both are sent; otherwise all=true → None (every artist).
    artist_ids = [artist_id] if artist_id is not None else None
    r = retranslate_posts.delay(artist_ids=artist_ids)
    return jsonify({"celery_task_id": r.id}), 202
