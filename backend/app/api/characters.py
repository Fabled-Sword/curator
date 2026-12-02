"""A character's page (services/character_page.py): its reference pictures,
the artists who draw it, its fandom and counts, and "Not this character" on a
reference."""

from __future__ import annotations

from quart import Blueprint, g, jsonify

from ..extensions import get_session
from ..services import visibility
from ..services.character_page import CharacterNotFound, CharacterPage

characters_bp = Blueprint("characters", __name__, url_prefix="/api/characters")


@characters_bp.route("/<int:tag_id>", methods=["GET"])
async def character_page(tag_id: int):
    async with get_session() as session:
        try:
            data = await CharacterPage(session, visibility.viewer_id(g.account)).read(tag_id)
        except CharacterNotFound:
            return jsonify({"error": "character not found"}), 404
    return jsonify(data)


@characters_bp.route("/<int:tag_id>/not-this/<int:image_id>", methods=["POST"])
async def not_this_character(tag_id: int, image_id: int):
    """Take the character off a picture shown as one of its references, and
    record the rejection. Its prototypes go at the next refresh, asked for
    here."""
    async with get_session() as session:
        page = CharacterPage(session, visibility.viewer_id(g.account))
        try:
            removed = await page.not_this_character(tag_id, image_id)
        except CharacterNotFound:
            return jsonify({"error": "character not found"}), 404
        if not removed:
            return jsonify({"error": "that picture doesn't carry this character"}), 404
        await session.commit()
    from ..tasks.ml import refresh_character_prototypes

    refresh_character_prototypes.delay()
    return jsonify({"ok": True})
