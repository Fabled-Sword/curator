"""Suggestions API: per-image ranked suggestions + accept/alias/dismiss."""

from quart import Blueprint, g, jsonify, request

from ..extensions import get_session
from ..models.tag import TagKind
from ..services import visibility
from ..services.character_proposal_service import CharacterProposalService
from ..services.ml.allowlist import AllowlistService
from ..services.ml.sidecar_suggestions import (
    SUGGESTIBLE_KINDS,
    dismiss_new,
    sidecar_key,
    undismiss_new,
)
from ..services.ml.suggestions import SuggestionService
from ..services.tag_service import TagService, TagValidationError, normalize_tag_name

suggestions_bp = Blueprint("suggestions", __name__, url_prefix="/api")
# A picture's suggestions answer 404 for a picture the caller can't see, and a
# selection keeps only the pictures it can (services/visibility.py).
suggestions_bp.before_request(visibility.refuse_a_hidden_image)



@suggestions_bp.route("/images/<int:image_id>/suggestions", methods=["GET"])
async def get_suggestions(image_id: int):
    # ?min=<float> overrides the per-head suggest thresholds for INCLUSION. The
    # rail sends min=0 in its single per-image fetch to get EVERY head (each row
    # still carries above_threshold vs its natural cut), then derives the panel
    # (above_threshold) and the typed dropdown (all, filtered by text) client-side
    # — no second request. Omitted → only above-threshold rows.
    override = None
    raw_min = request.args.get("min")
    if raw_min is not None:
        try:
            override = min(1.0, max(0.0, float(raw_min)))
        except ValueError:
            return jsonify({"error": "min must be a float in [0,1]"}), 400
    async with get_session() as session:
        sl = await SuggestionService(session).for_image(
            image_id, threshold_override=override, include_sidecars=True,
        )
        groups = await CharacterProposalService(session).guesses_for_image(image_id)
    return jsonify(
        {
            "by_category": {
                cat: [
                    {
                        "canonical_tag_id": s.canonical_tag_id,
                        "display_name": s.display_name,
                        "category": s.category,
                        "score": round(s.score, 4),
                        "source": s.source,
                        # whether the score cleared the head's own suggest cut.
                        # The single min=0 fetch returns every head; the panel
                        # shows above_threshold, the typed dropdown shows all and
                        # annotates each match with its score.
                        "above_threshold": s.above_threshold,
                        # operator dismissed this tag for this image — surfaced
                        # (not dropped) so the rail can show it rejected + offer
                        # one-click un-reject.
                        "rejected": s.rejected,
                        # the crop region that produced this tag —
                        # {bbox,kind,detector} or null (whole-image won). Drives
                        # the hover→overlay highlight.
                        "grounding": s.grounding,
                        # the sidecars that also name this tag ('post',
                        # 'hydrus'); the rail labels the row with them.
                        "sidecar_sources": list(s.sidecar_sources),
                    }
                    for s in items
                ]
                for cat, items in sl.by_category.items()
            },
            # Tags the picture's sidecars name, for the sources switched on in
            # the ML settings. canonical_tag_id null = a new tag, created on
            # accept ({name, kind}); dismissed by its key.
            "from_sidecars": [
                {
                    "key": s.key,
                    "display_name": s.display_name,
                    "category": s.kind,
                    "canonical_tag_id": s.canonical_tag_id,
                    "sources": list(s.sources),
                    "rejected": s.rejected,
                }
                for s in sl.sidecar
            ],
            # The name guesses of the unnamed-character groups this picture is
            # in (CharacterProposalService.guesses_for_image). Shaped like the
            # sidecar rows; accepting one tags only this picture.
            "from_groups": groups,
        }
    )


@suggestions_bp.route(
    "/images/<int:image_id>/suggestions/accept", methods=["POST"]
)
async def accept_suggestion(image_id: int):
    """Apply a suggested tag: {tag_id}, or {name, kind} for a sidecar tag that
    names no existing tag, which creates it first."""
    body = await request.get_json()
    if not body or ("tag_id" not in body and "name" not in body):
        return jsonify({"error": "tag_id or name required"}), 400
    async with get_session() as session:
        tag_id = body.get("tag_id")
        if tag_id is None:
            kind = body.get("kind") or "general"
            if kind not in SUGGESTIBLE_KINDS:
                allowed = ", ".join(SUGGESTIBLE_KINDS)
                return jsonify({"error": f"kind must be one of {allowed}"}), 400
            name = normalize_tag_name(str(body.get("name") or ""))[:255]
            try:
                tag = await TagService(session).find_or_create(name, TagKind(kind))
            except TagValidationError as exc:
                return jsonify({"error": str(exc)}), 400
            tag_id = tag.id
            await undismiss_new(session, image_id, sidecar_key(kind, name))
        await AllowlistService(session).accept(image_id, tag_id)
        await session.commit()
    return jsonify({"accepted": True, "tag_id": tag_id})


@suggestions_bp.route(
    "/images/<int:image_id>/suggestions/dismiss", methods=["POST"]
)
async def dismiss_suggestion(image_id: int):
    """Dismiss a suggestion on this picture: {tag_id}, or {key} for a sidecar
    tag that names no existing tag."""
    body = await request.get_json()
    if not body or ("tag_id" not in body and "key" not in body):
        return jsonify({"error": "tag_id or key required"}), 400
    async with get_session() as session:
        if body.get("tag_id") is not None:
            await AllowlistService(session).dismiss(image_id, body["tag_id"])
        else:
            await dismiss_new(session, image_id, str(body["key"]))
        await session.commit()
    return "", 204


@suggestions_bp.route(
    "/images/<int:image_id>/suggestions/undismiss", methods=["POST"]
)
async def undismiss_suggestion(image_id: int):
    """Reverse a per-image dismissal (reject-recovery). Idempotent — undoing a
    tag that isn't rejected is a no-op delete. {tag_id}, or {key} for a
    sidecar tag that names no existing tag."""
    body = await request.get_json()
    if not body or ("tag_id" not in body and "key" not in body):
        return jsonify({"error": "tag_id or key required"}), 400
    async with get_session() as session:
        if body.get("tag_id") is not None:
            await AllowlistService(session).undismiss(image_id, body["tag_id"])
        else:
            await undismiss_new(session, image_id, str(body["key"]))
        await session.commit()
    return "", 204


@suggestions_bp.route("/suggestions/bulk", methods=["POST"])
async def bulk_suggestions():
    body = await request.get_json()
    if not body or "image_ids" not in body:
        return jsonify({"error": "image_ids required"}), 400
    raw = body["image_ids"]
    if not isinstance(raw, list) or not raw:
        return jsonify({"error": "image_ids must be a non-empty list"}), 400
    try:
        ids = [int(x) for x in raw]
    except (TypeError, ValueError):
        return jsonify({"error": "image_ids must be integers"}), 400
    if len(ids) > 200:
        return jsonify({"error": "selection too large (max 200)"}), 400
    try:
        threshold = float(body.get("threshold", 0.8))
    except (TypeError, ValueError):
        threshold = 0.8
    threshold = min(1.0, max(0.0, threshold))
    async with get_session() as session:
        ids = await visibility.only_visible(session, ids, visibility.viewer_id(g.account))
        suggestions = await SuggestionService(session).for_selection(
            ids, threshold=threshold
        ) if ids else []
    return jsonify(
        {
            "suggestions": suggestions,
            "evaluated": len(ids),
            "threshold": threshold,
        }
    )


def _image_ids(body, cap: int):
    """The `image_ids` list from a request body, or an error response."""
    raw = (body or {}).get("image_ids")
    if not isinstance(raw, list) or not raw:
        return None, (jsonify({"error": "image_ids must be a non-empty list"}), 400)
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in raw):
        return None, (jsonify({"error": "image_ids must be integers"}), 400)
    if len(raw) > cap:
        return None, (jsonify({"error": f"too many images (max {cap})"}), 400)
    return list(dict.fromkeys(raw)), None


@suggestions_bp.route("/suggestions/per-image", methods=["POST"])
async def per_image_suggestions():
    """Each picture's top suggestions, for the gallery grid."""
    ids, err = _image_ids(await request.get_json(silent=True), 100)
    if err:
        return err
    async with get_session() as session:
        ids = await visibility.only_visible(session, ids, visibility.viewer_id(g.account))
        by_id = await SuggestionService(session).for_images(ids) if ids else {}
    return jsonify({"suggestions": {str(k): v for k, v in by_id.items()}})


@suggestions_bp.route("/suggestions/bulk/accept", methods=["POST"])
async def bulk_accept_suggestion():
    """Accept one suggested tag across a selection. It is added only to the
    pictures it is still a suggestion for, the same set the consensus list
    previewed; the rest of the selection is left alone."""
    body = await request.get_json(silent=True)
    ids, err = _image_ids(body, 200)
    if err:
        return err
    tag_id = (body or {}).get("tag_id")
    if not isinstance(tag_id, int) or isinstance(tag_id, bool):
        return jsonify({"error": "tag_id required"}), 400
    async with get_session() as session:
        ids = await visibility.only_visible(session, ids, visibility.viewer_id(g.account))
        hits = await SuggestionService(session).suggesting(ids, tag_id) if ids else []
        allow = AllowlistService(session)
        for image_id in hits:
            await allow.accept(image_id, tag_id)
        await session.commit()
    return jsonify({"tag_id": tag_id, "accepted": len(hits), "image_ids": hits})
