"""Artist API: overview aggregates, paged images, and the profile's pictures.

  GET /api/artist/<slug>          the artist page's header, with its profile
  GET /api/artist/<slug>/images   a page of the artist's pictures
  GET /api/artist/<slug>/banner   the profile's banner, full size
  GET /api/artist/<slug>/avatar   the profile's avatar, as its thumbnail

The banner and avatar answer only a caller who can see the artist, and never
hand a viewer a picture kept from viewers (services/artist_profile.py).
"""

from quart import Blueprint, abort, g, jsonify, request, send_from_directory
from sqlalchemy import select

from ..extensions import get_session
from ..frontend import file_within
from ..locations import CONTENT_ROOT, THUMBS_DIR
from ..models import Artist
from ..services import artist_profile, visibility
from ..services.artist_service import ArtistService
from ..services.gallery_service import content_relpath, thumbnail_relpath

artist_bp = Blueprint("artist", __name__, url_prefix="/api/artist")

# The address names the chosen picture (?v=<id>), so a browser may keep it.
_PICTURE_HEADERS = {"Cache-Control": "private, max-age=3600"}


@artist_bp.route("/<slug>", methods=["GET"])
async def overview(slug: str):
    async with get_session() as session:
        svc = ArtistService(session)
        data = await svc.overview(slug, viewer=visibility.viewer_id(g.account))
    if data is None:
        return jsonify({"error": "artist not found"}), 404
    return jsonify(data)


@artist_bp.route("/<slug>/images", methods=["GET"])
async def images(slug: str):
    cursor = request.args.get("cursor") or None
    try:
        limit = int(request.args.get("limit", "60"))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    async with get_session() as session:
        svc = ArtistService(session)
        try:
            page = await svc.images(
                slug, cursor=cursor, limit=limit, viewer=visibility.viewer_id(g.account),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    if page is None:
        return jsonify({"error": "artist not found"}), 404
    return jsonify({"images": page.images, "next_cursor": page.next_cursor})


async def _profile_picture(slug: str, which: str):
    async with get_session() as session:
        artist = (await session.execute(
            select(Artist).where(Artist.slug == slug)
        )).scalar_one_or_none()
        img = artist and await artist_profile.picture(
            session, artist, which, visibility.viewer_id(g.account),
        )
    if not img:
        abort(404)
    if which == "avatar":
        root, rel = THUMBS_DIR, thumbnail_relpath(img.thumbnail_path, img.sha256, img.mime)
    else:
        root, rel = CONTENT_ROOT, content_relpath(img.path)
    if not file_within(root, rel):
        abort(404)
    response = await send_from_directory(root, rel)
    response.headers.update(_PICTURE_HEADERS)
    return response


@artist_bp.route("/<slug>/banner", methods=["GET"])
async def banner(slug: str):
    return await _profile_picture(slug, "banner")


@artist_bp.route("/<slug>/avatar", methods=["GET"])
async def avatar(slug: str):
    return await _profile_picture(slug, "avatar")
