"""The home page an account lands on when it doesn't curate
(services/viewer_home.py).

  GET /api/home   {artists, collections}: what opened to the account most
                  recently, newest first, each with its picture count and
                  cover. The page's feed of posts is GET /api/posts.

Editors and admins may call it too; for them an item opened on its earliest
release date that has passed, whoever that release reaches.
"""

from quart import Blueprint, g, jsonify

from ..extensions import get_session
from ..services import viewer_home, visibility

home_bp = Blueprint("home", __name__, url_prefix="/api/home")


@home_bp.route("", methods=["GET"])
async def newly_opened():
    async with get_session() as session:
        return jsonify(
            await viewer_home.newly_opened(session, visibility.viewer_id(g.account))
        )
