"""Unnamed characters: the look-alike groups of untagged pictures, reviewed a
batch at a time.

    GET  /api/characters/proposals?offset=&limit=   open groups, next batch each
    GET  /api/characters/proposals/<id>             one open group, next batch
    POST /api/characters/proposals/<id>/name        tag the batch's kept pictures
    POST /api/characters/proposals/<id>/dismiss     don't offer this group again
"""

from quart import Blueprint, jsonify, request

from ..extensions import get_session
from ..services.character_proposal_service import (
    CharacterProposalError,
    CharacterProposalService,
)

character_proposals_bp = Blueprint("character_proposals", __name__, url_prefix="/api")


def _err(exc: CharacterProposalError):
    status = 404 if "not found" in str(exc) else 400
    return jsonify({"error": str(exc)}), status


def _ids(body: dict, key: str):
    raw = body.get(key, [])
    if not isinstance(raw, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in raw
    ):
        return None
    return raw


def _opt_int(body: dict, key: str):
    v = body.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


@character_proposals_bp.route("/characters/proposals", methods=["GET"])
async def list_proposals():
    offset = max(0, request.args.get("offset", 0, type=int))
    limit = min(50, max(1, request.args.get("limit", 10, type=int)))
    async with get_session() as session:
        out = await CharacterProposalService(session).list_pending(offset=offset, limit=limit)
    return jsonify(out)


@character_proposals_bp.route("/characters/proposals/<int:pid>", methods=["GET"])
async def get_proposal(pid: int):
    async with get_session() as session:
        card = await CharacterProposalService(session).get_pending(pid)
    if card is None:
        return jsonify({"error": f"group {pid} is not open"}), 404
    return jsonify(card)


@character_proposals_bp.route("/characters/proposals/<int:pid>/name", methods=["POST"])
async def name_proposal(pid: int):
    body = await request.get_json(silent=True) or {}
    keep = _ids(body, "image_ids")
    left_out = _ids(body, "left_out")
    if keep is None or left_out is None:
        return jsonify({"error": "image_ids and left_out must be lists of picture ids"}), 400
    name = body.get("name")
    if name is not None and not isinstance(name, str):
        return jsonify({"error": "name must be a string"}), 400
    async with get_session() as session:
        try:
            out = await CharacterProposalService(session).name(
                pid, image_ids=keep, left_out=left_out,
                tag_id=_opt_int(body, "tag_id"), name=name,
                fandom_id=_opt_int(body, "fandom_id"),
            )
        except (CharacterProposalError, ValueError) as exc:
            return _err(CharacterProposalError(str(exc)))
        await session.commit()
    # The named pictures are the character's newest references.
    from ..tasks.ml import refresh_character_prototypes

    refresh_character_prototypes.delay()
    return jsonify(out)


@character_proposals_bp.route("/characters/proposals/<int:pid>/dismiss", methods=["POST"])
async def dismiss_proposal(pid: int):
    async with get_session() as session:
        try:
            await CharacterProposalService(session).dismiss(pid)
        except CharacterProposalError as exc:
            return _err(exc)
        await session.commit()
    return jsonify({"ok": True})
