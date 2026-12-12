"""ML admin API: settings + backfill trigger."""

from quart import Blueprint, jsonify, request

from ..extensions import get_session
from ..models import MLSettings
from ..services.ml import picture_text
from ..services.ml.heads import AUTO_APPLY_THRESHOLD_MAX, AUTO_APPLY_THRESHOLD_MIN

ml_admin_bp = Blueprint("ml_admin", __name__, url_prefix="/api/ml")


# Crop-proposer / detector config. Announced to the GPU agent in the lease
# → tunable here with no restart. weights = ultralytics name | URL | hf_repo::file
# (empty, or enabled off, skips that proposer).
_DETECTOR_FIELDS = (
    "detector_person_enabled",
    "detector_person_weights",
    "detector_person_conf",
    "detector_anatomy_enabled",
    "detector_anatomy_weights",
    "detector_anatomy_conf",
    "detector_panel_enabled",
    "detector_panel_weights",
    "detector_panel_conf",
    "detector_max_figures",
    "detector_max_components",
    "detector_max_panels",
    "detector_max_regions",
    "detector_dedupe_iou",
)

_EDITABLE = (
    "cpu_embed_enabled",
    "video_frame_interval_seconds",
    "video_max_frames",
    "head_min_positives",
    "head_auto_apply_precision",
    "head_auto_apply_enabled",
    "head_auto_apply_min_positives",
    "ccip_match_threshold",
    "ccip_auto_apply_enabled",
    "ccip_auto_apply_threshold",
    "presentation_auto_apply_enabled",
    "presentation_auto_apply_threshold",
    "presentation_conflict_threshold",
    "process_auto_apply_enabled",
    "process_auto_apply_threshold",
    "process_conflict_threshold",
    "embedder_model_name",
    "embedder_model_version",
    # Discord drop grouping. Operator-facing because the quality bar
    # is a judgement no test can settle: too greedy merges distinct pieces, too
    # shy leaves a drop scattered.
    "discord_grouping_enabled",
    "discord_group_max_distance",
    "discord_group_window_minutes",
    # E3: how long a grouping stays open, and the anti-thrash rule that keeps
    # a growing one from monopolising the feed.
    "discord_group_close_after_hours",
    "discord_group_resurface_min_images",
    "discord_group_resurface_cooldown_hours",
    # Sidecar tags as suggestions, one switch per source.
    "sidecar_post_tags_enabled",
    "sidecar_hydrus_tags_enabled",
    # Search by description: the gallery offer, the search and its download.
    "describe_search_enabled",
    # Reading the text in pictures on the GPU agent. Turning it on queues the
    # library; turning it off takes back the jobs still waiting.
    "text_reading_enabled",
    # Re-reading Japanese pages with manga-ocr, its own download; on queues
    # the pictures named Japanese, off takes back what is still waiting.
    "text_reading_japanese_enabled",
    # Reading the text in pictures with the translation service too, on its
    # CPU; on starts the sweep, off stops it at its next chunk.
    "text_reading_interpreter_enabled",
    *_DETECTOR_FIELDS,
)


# Supported embedders for the Settings dropdown — all 1152-d so a swap is a
# drop-in (re-embed + retrain, no schema change). Server-authoritative so the UI
# never free-types a model name.
SUPPORTED_EMBEDDERS = (
    {
        "name": "google/siglip2-so400m-patch16-512",
        "version": "siglip2-so400m-patch16-512",
        "label": "SigLIP 2 · so400m · 512px (recommended)",
        "dim": 1152,
    },
    {
        "name": "google/siglip2-so400m-patch16-384",
        "version": "siglip2-so400m-patch16-384",
        "label": "SigLIP 2 · so400m · 384px (faster)",
        "dim": 1152,
    },
    {
        "name": "google/siglip-so400m-patch14-384",
        "version": "siglip-so400m-patch14-384",
        "label": "SigLIP 1 · so400m · 384px (original)",
        "dim": 1152,
    },
)


@ml_admin_bp.route("/embedder-models", methods=["GET"])
async def embedder_models():
    return jsonify({"models": list(SUPPORTED_EMBEDDERS)})


@ml_admin_bp.route("/settings", methods=["GET"])
async def get_settings():
    async with get_session() as session:
        s = await MLSettings.load(session)
    # Table-driven off _EDITABLE (which PATCH also writes) so a new settings field
    # can never be silently absent from GET — the split that historically dropped
    # fields. _EDITABLE already includes *_DETECTOR_FIELDS.
    return jsonify({f: getattr(s, f) for f in _EDITABLE})


@ml_admin_bp.route("/settings", methods=["PATCH"])
async def patch_settings():
    body = await request.get_json()
    if not isinstance(body, dict):
        return jsonify({"error": "body must be an object"}), 400
    async with get_session() as session:
        s = await MLSettings.load(session)

        # Merge the patch over current values, then validate the result as a
        # whole — the store-floor invariant couples three fields, so they
        # can't be checked one at a time.
        proposed = {f: getattr(s, f) for f in _EDITABLE}
        for field in _EDITABLE:
            if field in body:
                proposed[field] = body[field]

        err = _validate(proposed)
        if err is not None:
            return jsonify({"error": err}), 400

        interpreter_was = s.text_reading_interpreter_enabled
        interpreter_now = bool(proposed["text_reading_interpreter_enabled"])
        reading_was = s.text_reading_enabled
        reading_now = bool(proposed["text_reading_enabled"])
        japanese_was = reading_was and s.text_reading_japanese_enabled
        japanese_now = reading_now and bool(proposed["text_reading_japanese_enabled"])
        for field in _EDITABLE:
            setattr(s, field, proposed[field])
        if reading_was and not reading_now:
            await session.execute(picture_text.unqueue_statement())
        if japanese_was and not japanese_now:
            await session.execute(picture_text.unqueue_japanese_statement())
        await session.commit()
    if (reading_now and not reading_was) or (japanese_now and not japanese_was):
        from ..tasks.gpu_queue import enqueue_text_reading

        enqueue_text_reading.delay()
    if interpreter_now and not interpreter_was:
        from ..tasks.translation import read_pictures_with_interpreter

        read_pictures_with_interpreter.delay()
    return await get_settings()


def _validate(p: dict) -> str | None:
    """Returns an error string if the proposed settings are invalid, else None."""
    # Video embedding.
    if p["video_frame_interval_seconds"] <= 0:
        return "video_frame_interval_seconds must be > 0"
    if p["video_max_frames"] < 1:
        return "video_max_frames must be >= 1"
    # Head training.
    if int(p["head_min_positives"]) < 1:
        return "head_min_positives must be >= 1"
    if not (AUTO_APPLY_THRESHOLD_MIN <= float(p["head_auto_apply_precision"]) <= AUTO_APPLY_THRESHOLD_MAX):
        return f"head_auto_apply_precision must be between {AUTO_APPLY_THRESHOLD_MIN} and {AUTO_APPLY_THRESHOLD_MAX}"
    if int(p["head_auto_apply_min_positives"]) < 1:
        return "head_auto_apply_min_positives must be >= 1"
    if not (AUTO_APPLY_THRESHOLD_MIN <= float(p["ccip_match_threshold"]) <= AUTO_APPLY_THRESHOLD_MAX):
        return f"ccip_match_threshold must be between {AUTO_APPLY_THRESHOLD_MIN} and {AUTO_APPLY_THRESHOLD_MAX}"
    if not (AUTO_APPLY_THRESHOLD_MIN <= float(p["ccip_auto_apply_threshold"]) <= AUTO_APPLY_THRESHOLD_MAX):
        return f"ccip_auto_apply_threshold must be between {AUTO_APPLY_THRESHOLD_MIN} and {AUTO_APPLY_THRESHOLD_MAX}"
    # Presentation chrome auto-hide. Auto-apply runs high (hiding is
    # consequential); the conflict cut is a plain probability [0,1].
    if not (AUTO_APPLY_THRESHOLD_MIN <= float(p["presentation_auto_apply_threshold"]) <= AUTO_APPLY_THRESHOLD_MAX):
        return f"presentation_auto_apply_threshold must be between {AUTO_APPLY_THRESHOLD_MIN} and {AUTO_APPLY_THRESHOLD_MAX}"
    if not (0.0 <= float(p["presentation_conflict_threshold"]) <= 1.0):
        return "presentation_conflict_threshold must be between 0 and 1"
    # Process auto-apply. wip/editor stay VISIBLE so a false apply is
    # low-harm (excludes-from-training + a review flag), but keep the same bar.
    if not (AUTO_APPLY_THRESHOLD_MIN <= float(p["process_auto_apply_threshold"]) <= AUTO_APPLY_THRESHOLD_MAX):
        return f"process_auto_apply_threshold must be between {AUTO_APPLY_THRESHOLD_MIN} and {AUTO_APPLY_THRESHOLD_MAX}"
    if not (0.0 <= float(p["process_conflict_threshold"]) <= 1.0):
        return "process_conflict_threshold must be between 0 and 1"
    # Discord drop grouping. max_distance is a cosine DISTANCE, so
    # unlike the *_threshold family above it is not on the auto-apply scale:
    # 0 is identical and 1 is unrelated, and both ends are legal. The upper
    # bound is 1.0 rather than AUTO_APPLY_THRESHOLD_MAX for that reason.
    if not (0.0 <= float(p["discord_group_max_distance"]) <= 1.0):
        return "discord_group_max_distance must be between 0 and 1"
    if float(p["discord_group_window_minutes"]) <= 0:
        return "discord_group_window_minutes must be > 0"
    # A group must stay open at least as long as the drop window it was cut
    # with, or the joiner could never reach a message the grouper deferred —
    # the two would fight, and the symptom (drops that never grow) would look
    # like the predicate failing rather than a settings contradiction.
    if float(p["discord_group_close_after_hours"]) * 60 < float(p["discord_group_window_minutes"]):
        return "discord_group_close_after_hours must be at least the drop window"
    if int(p["discord_group_resurface_min_images"]) < 1:
        return "discord_group_resurface_min_images must be >= 1"
    if float(p["discord_group_resurface_cooldown_hours"]) < 0:
        return "discord_group_resurface_cooldown_hours must be >= 0"
    for key in (
        "sidecar_post_tags_enabled", "sidecar_hydrus_tags_enabled",
        "describe_search_enabled", "text_reading_enabled",
        "text_reading_japanese_enabled", "text_reading_interpreter_enabled",
    ):
        if not isinstance(p[key], bool):
            return f"{key} must be true or false"
    # Embedder model swap: both must be non-empty. Changing them means a
    # different embedding space — the operator must re-embed + retrain after.
    for key in ("embedder_model_name", "embedder_model_version"):
        if not str(p[key]).strip():
            return f"{key} must not be empty"
    # Crop proposers. Weights may be empty (that proposer is just off);
    # confidences are probabilities; caps are positive counts; IoU is [0,1].
    for key in ("detector_person_conf", "detector_anatomy_conf", "detector_panel_conf"):
        if not (0.0 <= float(p[key]) <= 1.0):
            return f"{key} must be between 0 and 1"
    for key in (
        "detector_max_figures", "detector_max_components",
        "detector_max_panels", "detector_max_regions",
    ):
        if int(p[key]) < 1:
            return f"{key} must be >= 1"
    if not (0.0 <= float(p["detector_dedupe_iou"]) <= 1.0):
        return "detector_dedupe_iou must be between 0 and 1"
    return None


@ml_admin_bp.route("/backfill", methods=["POST"])
async def trigger_backfill():
    from ..tasks.ml import backfill

    r = backfill.delay()
    return jsonify({"celery_task_id": r.id}), 202
