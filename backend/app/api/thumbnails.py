"""Thumbnail admin API: backfill trigger."""

from quart import Blueprint, jsonify

thumbnails_bp = Blueprint("thumbnails", __name__, url_prefix="/api/thumbnails")


@thumbnails_bp.route("/backfill", methods=["POST"])
async def trigger_backfill():
    """Queue the backfill scan and hand back its Celery task id. The scan reads
    every image's thumbnail file, which takes minutes on a large library, so it
    runs as a task and the card polls /api/admin/maintenance/task-result/<id>
    for its counts ({scanned, enqueued, ok, regenerated})."""
    from ..tasks.thumbnail import backfill_thumbnails

    async_result = backfill_thumbnails.delay()
    return jsonify({"task_id": async_result.id, "status": "queued"}), 202
