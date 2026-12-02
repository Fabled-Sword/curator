"""Making and revoking share links (services/share_links.py).

  GET    /api/share-links?collection_id=N | ?post_id=N   the item's live links
  POST   /api/share-links   {collection_id | post_id, label?, expires_at?}
                            201 {link, token}: the token is readable only now
  PATCH  /api/share-links/<id>   {label?, expires_at?}   (null: never expires)
  DELETE /api/share-links/<id>   revokes it; it stops working at once

Every call needs `curate`. A collection's links are made and revoked by its
owner and by the people it lets change it (its editors, api/collections.py),
whoever made the link; a post's are any editor's. An item the caller can't
share answers 404.
"""

from datetime import UTC, datetime

from quart import Blueprint, g, jsonify, request

from ..extensions import get_session
from ..models import ReleasePost, ShareLink
from ..services import share_links, sharing

share_links_bp = Blueprint("share_links", __name__, url_prefix="/api/share-links")


def _item(raw: dict) -> tuple[int | None, int | None]:
    """(collection_id, post_id) from a query or a body: exactly one of them."""
    def as_id(v):
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            raise ValueError("ids are whole numbers")
        try:
            return int(v)
        except (TypeError, ValueError):
            raise ValueError("ids are whole numbers") from None
    cid, pid = as_id(raw.get("collection_id")), as_id(raw.get("post_id"))
    if (cid is None) == (pid is None):
        raise ValueError("name one collection_id or one post_id")
    return cid, pid


async def _may_share(session, collection_id: int | None, post_id: int | None) -> bool:
    if collection_id is not None:
        return await sharing.access(session, collection_id, g.account.id) in ("owner", "edit")
    return await session.get(ReleasePost, post_id) is not None


async def _own_link(session, link_id: int) -> ShareLink | None:
    link = await session.get(ShareLink, link_id)
    if link is None or link.revoked_at is not None:
        return None
    if not await _may_share(session, link.collection_id, link.release_post_id):
        return None
    return link


def _missing():
    return jsonify({"error": "not_found"}), 404


@share_links_bp.route("", methods=["GET"])
async def list_links():
    try:
        cid, pid = _item(request.args)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if not await _may_share(session, cid, pid):
            return _missing()
        return jsonify({"links": await share_links.links_of(
            session, collection_id=cid, post_id=pid,
        )})


@share_links_bp.route("", methods=["POST"])
async def create_link():
    body = await request.get_json(silent=True) or {}
    try:
        cid, pid = _item(body)
        label = share_links.clean_label(body.get("label"))
        expires = share_links.parse_expiry(body.get("expires_at"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if not await _may_share(session, cid, pid):
            return _missing()
        link, token = await share_links.make(
            session, collection_id=cid, post_id=pid, label=label, expires_at=expires,
            by=g.account.id,
        )
        await session.commit()
        await session.refresh(link)
        return jsonify({
            "link": share_links.link_json(link, g.account.username), "token": token,
        }), 201


@share_links_bp.route("/<int:link_id>", methods=["PATCH"])
async def update_link(link_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        link = await _own_link(session, link_id)
        if link is None:
            return _missing()
        try:
            if "label" in body:
                link.label = share_links.clean_label(body["label"])
            if "expires_at" in body:
                link.expires_at = share_links.parse_expiry(body["expires_at"])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        await session.commit()
        await session.refresh(link)
        return jsonify({"link": share_links.link_json(link)})


@share_links_bp.route("/<int:link_id>", methods=["DELETE"])
async def revoke_link(link_id: int):
    async with get_session() as session:
        link = await _own_link(session, link_id)
        if link is None:
            return _missing()
        link.revoked_at = datetime.now(UTC)
        await session.commit()
    return "", 204
