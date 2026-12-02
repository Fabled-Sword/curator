"""What a share link shows, to anyone holding it (services/share_links.py).

  GET /s/<token>/item?offset=N   the shared collection or post and a page of
                                 its pictures, or only its name and when it
                                 opens while it is scheduled

The page itself is the app's, at /s/<token>; the pictures' files are served
at /s/<token>/content/<image_id> and /s/<token>/thumbs/<image_id>
(frontend.py). None of these needs an account, and the sign-in gate leaves
/s/ alone: the token is the permission. An unknown, revoked or expired token
is a bare 404.
"""

from quart import Blueprint, jsonify, request

from ..extensions import get_session
from ..services import share_links

shared_bp = Blueprint("shared", __name__)

# Search engines don't list what a link shows, and the token in the address
# isn't sent on to other sites.
PRIVATE_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
}


def _not_found():
    return jsonify({"error": "not_found"}), 404, PRIVATE_HEADERS


@shared_bp.route("/s/<token>/item", methods=["GET"])
async def shared_item(token: str):
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        offset = 0
    async with get_session() as session:
        link = await share_links.live(session, token)
        if link is None:
            return _not_found()
        body = await share_links.shown(session, link, token, offset=offset)
    return jsonify(body), 200, {**PRIVATE_HEADERS, "Cache-Control": "no-store"}
