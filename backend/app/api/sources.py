"""Sources: moving a source, with the posts and pictures it brought in, to
another artist."""

from quart import Blueprint, jsonify, request

from ..extensions import get_session
from ..services.source_service import ArtistNotFoundError, SourceService
from ._responses import error_response as _bad

sources_bp = Blueprint("sources", __name__, url_prefix="/api/sources")


@sources_bp.route("/<int:source_id>/reassign", methods=["POST"])
async def reassign_source(source_id: int):
    """Move this source to another artist. Files don't move (the library folder
    is named once); the source, its posts and its pictures are re-attributed.
    Body: {target_artist_id}."""
    body = await request.get_json(silent=True) or {}
    target = body.get("target_artist_id")
    if not isinstance(target, int):
        return _bad("invalid_body", detail="target_artist_id (int) required")
    async with get_session() as session:
        try:
            record = await SourceService(session).reassign(source_id, target)
        except ArtistNotFoundError:
            return _bad("artist_not_found", detail="target artist not found", status=404)
        except LookupError:
            return _bad("not_found", status=404)
    return jsonify(record)
