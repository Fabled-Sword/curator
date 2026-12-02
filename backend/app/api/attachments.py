"""Attachment download: streams a preserved non-art post file.

An account without curate gets a post's attachment when it can see one of
the post's pictures (services/visibility.py); an attachment of no post, or of
a post it can't see, is 404 to it.
"""

from quart import Blueprint, g, jsonify, send_file

from ..extensions import get_session
from ..models import PostAttachment
from ..services import visibility
from ..services.provenance_service import ProvenanceService

attachments_bp = Blueprint(
    "attachments", __name__, url_prefix="/api/attachments"
)


@attachments_bp.route("/<int:attachment_id>/download", methods=["GET"])
async def download(attachment_id: int):
    async with get_session() as session:
        att = await session.get(PostAttachment, attachment_id)
        viewer = visibility.viewer_id(g.account)
        if att is None or (viewer is not None and (
            att.post_id is None
            or not await ProvenanceService(session, viewer).post_seen(att.post_id)
        )):
            return jsonify({"error": "not found"}), 404
        path = att.path
        filename = att.original_filename
        mimetype = att.mime or "application/octet-stream"
    return await send_file(
        path,
        mimetype=mimetype,
        as_attachment=True,
        attachment_filename=filename,
    )
