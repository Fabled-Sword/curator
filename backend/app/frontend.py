"""Serves the built Vue SPA from frontend/dist/ with history-mode fallback,
the library's files at /content/ and thumbnails at /thumbs/, and the files
of a shared item at /s/<token>/content/<image_id> and
/s/<token>/thumbs/<image_id>.

An account without `curate` gets a file only when it can see the picture the
file belongs to (services/visibility.py): a library file by its recorded
path, a thumbnail by the sha256 it is named after. Anything else under those
folders answers 404 to it, the same as a file that isn't there.

A share link's files need no account: the link's token is the permission,
and it opens only the pictures its item shows (services/share_links.py).
"""

from pathlib import Path

from quart import Blueprint, abort, g, jsonify, send_from_directory
from sqlalchemy import select

from .extensions import get_session
from .locations import CONTENT_ROOT, THUMBS_DIR
from .models import ImageRecord
from .services import share_links, visibility
from .services.gallery_service import content_relpath, thumbnail_relpath

FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"

frontend_bp = Blueprint("frontend", __name__)


def file_within(root: Path, subpath: str) -> bool:
    """Whether `subpath` names a file inside `root`. Refuses anything that
    escapes it, compared resolved to resolved."""
    target = (root / subpath).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return False
    return target.is_file()


async def _may_open(column, value) -> bool:
    """Whether the caller may have the file of the picture whose `column` is
    `value`. The GPU agent, signed in by its token rather than an account
    (gate.py), reads library files to work on them."""
    account = g.get("account")
    if account is None:
        return True
    uid = visibility.viewer_id(account)
    if uid is None:
        return True
    async with get_session() as session:
        found = await session.execute(
            select(ImageRecord.id).where(column == value, visibility.image_visible(uid)).limit(1)
        )
    return found.first() is not None


@frontend_bp.route("/content/<path:subpath>")
async def serve_content(subpath: str):
    """Serve a file from the library.

    Without this route the SPA catch-all below would swallow file requests
    and return index.html, leaving the browser a grey placeholder.
    """
    if not file_within(CONTENT_ROOT, subpath):
        abort(404)
    if not await _may_open(ImageRecord.path, str(CONTENT_ROOT / subpath)):
        abort(404)
    return await send_from_directory(CONTENT_ROOT, subpath)


@frontend_bp.route("/thumbs/<path:subpath>")
async def serve_thumb(subpath: str):
    """Serve a thumbnail from Curator's config folder."""
    if not file_within(THUMBS_DIR, subpath):
        abort(404)
    if not await _may_open(ImageRecord.sha256, Path(subpath).stem):
        abort(404)
    return await send_from_directory(THUMBS_DIR, subpath)


# A shared picture is served by its id; the browser may keep it an hour.
_SHARED_FILE_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, max-age=3600",
}


async def _shared_file(token: str, image_id: int, *, thumbnail: bool):
    async with get_session() as session:
        link = await share_links.live(session, token)
        img = await share_links.picture(session, link, image_id) if link else None
    if img is None:
        abort(404)
    if thumbnail:
        root, rel = THUMBS_DIR, thumbnail_relpath(img.thumbnail_path, img.sha256, img.mime)
    else:
        root, rel = CONTENT_ROOT, content_relpath(img.path)
    if not file_within(root, rel):
        abort(404)
    response = await send_from_directory(root, rel)
    response.headers.update(_SHARED_FILE_HEADERS)
    return response


@frontend_bp.route("/s/<token>/content/<int:image_id>")
async def serve_shared_content(token: str, image_id: int):
    """A picture of a shared item, full size."""
    return await _shared_file(token, image_id, thumbnail=False)


@frontend_bp.route("/s/<token>/thumbs/<int:image_id>")
async def serve_shared_thumb(token: str, image_id: int):
    """A picture of a shared item, as its thumbnail."""
    return await _shared_file(token, image_id, thumbnail=True)


@frontend_bp.route("/")
@frontend_bp.route("/<path:subpath>")
async def serve_spa(subpath: str = ""):
    # The history-mode fallback is for pages. An /api path that no blueprint
    # matched is a missing endpoint, and has to say so: answered with the SPA's
    # HTML and a 200, a caller (the UI, the GPU agent) fails
    # parsing JSON instead of seeing a 404.
    if subpath == "api" or subpath.startswith("api/"):
        return jsonify({"error": "not_found"}), 404
    if subpath and (FRONTEND_DIST / subpath).is_file():
        return await send_from_directory(FRONTEND_DIST, subpath)
    response = await send_from_directory(FRONTEND_DIST, "index.html")
    # A share link's page (/s/<token>) carries its token in the address.
    if subpath.startswith("s/"):
        response.headers.update({
            "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
        })
    return response
