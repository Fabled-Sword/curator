"""Saved searches API: keep a gallery filter under a name, pin it to the top
of the gallery, open it again with its live picture count.

Each account has its own saved searches: every route reads and changes only
the caller's, and another account's id answers 404, as if it didn't exist.

A saved search stores the gallery's URL query for its filter (see
models.saved_search), so the gallery opens it like any other address. Its
count comes from the same filter parsing and scope the gallery uses, so the
number on the chip is the number of pictures the gallery shows.

  GET    /api/saved-searches              your saved searches, with counts
  POST   /api/saved-searches              {name, query, pinned?} → 201
  PATCH  /api/saved-searches/<id>         {name?, query?, pinned?}
  DELETE /api/saved-searches/<id>
  POST   /api/saved-searches/order        {ids: [...]} sets the pinned order
  POST   /api/saved-searches/<id>/opened  marks it seen; its "new" count restarts
"""

from datetime import UTC, datetime

from quart import Blueprint, g, jsonify, request
from sqlalchemy import func, select
from werkzeug.datastructures import MultiDict

from ..extensions import get_session
from ..models import SavedSearch
from ..services import visibility
from ..services.gallery_service import GalleryService
from .gallery import parse_filters

saved_searches_bp = Blueprint("saved_searches", __name__, url_prefix="/api/saved-searches")

MAX_NAME = 80
_MAX_VALUE = 2000
# The gallery query keys a saved search may hold: the filter, its sort, and
# the two ranked modes. Anything else in the address (a post being viewed, a
# scroll position) isn't part of a search.
_KEYS = frozenset({
    "tag_id", "tag_or", "tag_not", "artist_id", "media", "sort", "platform",
    "untagged", "no_artist", "include_hidden", "date_from", "date_to",
    "similar_to", "describe", "collection_id", "words",
})
# Ranked modes return the closest pictures, not a set with a size, so a saved
# search in one of them has no count.
_RANKED = ("describe", "similar_to")


def _clean_query(raw) -> dict:
    """The stored form of a gallery query, or ValueError naming what's wrong."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("query must be a non-empty object of gallery filter keys")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise ValueError(f"not a gallery filter: {', '.join(unknown)}")
    out = {}
    for key, value in raw.items():
        values = value if key == "tag_or" and isinstance(value, list) else [value]
        if not values or not all(isinstance(v, str) and 0 < len(v) <= _MAX_VALUE for v in values):
            raise ValueError(f"{key} must be text")
        out[key] = values if key == "tag_or" else values[0]
    if "similar_to" in out and not out["similar_to"].isdigit():
        raise ValueError("similar_to must be a picture id")
    if "describe" in out and len(out["describe"].strip()) > 200:
        raise ValueError("describe is at most 200 characters")
    parse_filters(_args(out))
    return out


def _args(query: dict) -> MultiDict:
    return MultiDict([
        (key, v) for key, value in query.items()
        for v in (value if isinstance(value, list) else [value])
    ])


def _clean_name(raw) -> str:
    name = raw.strip() if isinstance(raw, str) else ""
    if not 0 < len(name) <= MAX_NAME:
        raise ValueError(f"name must be 1–{MAX_NAME} characters")
    return name


def _mine():
    """The caller's saved searches."""
    return SavedSearch.user_id == g.account.id


async def _own(session, search_id: int) -> SavedSearch | None:
    """The caller's saved search with this id, or None (also for another
    account's, so ids don't tell whether one exists)."""
    return (await session.execute(
        select(SavedSearch).where(SavedSearch.id == search_id, _mine())
    )).scalar_one_or_none()


async def _name_taken(session, name: str, except_id: int | None = None) -> bool:
    stmt = select(SavedSearch.id).where(
        _mine(), func.lower(SavedSearch.name) == name.lower(),
    )
    if except_id is not None:
        stmt = stmt.where(SavedSearch.id != except_id)
    return (await session.execute(stmt)).first() is not None


async def _counts(session, row: SavedSearch) -> tuple[int | None, int | None]:
    """The pictures the search matches and how many arrived since it was last
    opened (or saved, if never opened). None for a ranked search, or a stored
    filter that no longer parses."""
    if any(k in row.query for k in _RANKED):
        return None, None
    try:
        filters, _sort = parse_filters(_args(row.query))
        return await GalleryService(session, visibility.viewer_id(g.account)).count(
            since=row.last_opened_at or row.created_at, **filters,
        )
    except ValueError:
        return None, None


async def _json(session, row: SavedSearch) -> dict:
    count, new = await _counts(session, row)
    return {
        "id": row.id, "name": row.name, "query": row.query,
        "pinned": row.pinned, "position": row.position,
        "count": count, "new": new,
    }


@saved_searches_bp.route("", methods=["GET"])
async def list_saved():
    async with get_session() as session:
        rows = (await session.execute(
            select(SavedSearch).where(_mine()).order_by(SavedSearch.position, SavedSearch.id)
        )).scalars().all()
        return jsonify([await _json(session, r) for r in rows])


@saved_searches_bp.route("", methods=["POST"])
async def create_saved():
    body = await request.get_json(silent=True) or {}
    try:
        name = _clean_name(body.get("name"))
        query = _clean_query(body.get("query"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if await _name_taken(session, name):
            return jsonify({"error": f"a saved search named “{name}” already exists"}), 409
        last = (await session.execute(
            select(func.max(SavedSearch.position)).where(_mine())
        )).scalar()
        row = SavedSearch(
            user_id=g.account.id, name=name, query=query, pinned=bool(body.get("pinned", True)),
            position=(last or 0) + 1,
        )
        session.add(row)
        await session.commit()
        return jsonify(await _json(session, row)), 201


@saved_searches_bp.route("/<int:search_id>", methods=["PATCH"])
async def update_saved(search_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        row = await _own(session, search_id)
        if row is None:
            return jsonify({"error": "no such saved search"}), 404
        try:
            if "name" in body:
                name = _clean_name(body["name"])
                if await _name_taken(session, name, except_id=row.id):
                    return jsonify({"error": f"a saved search named “{name}” already exists"}), 409
                row.name = name
            if "query" in body:
                row.query = _clean_query(body["query"])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        if "pinned" in body:
            row.pinned = bool(body["pinned"])
        await session.commit()
        return jsonify(await _json(session, row))


@saved_searches_bp.route("/<int:search_id>", methods=["DELETE"])
async def delete_saved(search_id: int):
    async with get_session() as session:
        row = await _own(session, search_id)
        if row is None:
            return jsonify({"error": "no such saved search"}), 404
        await session.delete(row)
        await session.commit()
    return "", 204


@saved_searches_bp.route("/order", methods=["POST"])
async def order_saved():
    body = await request.get_json(silent=True) or {}
    ids = body.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
        return jsonify({"error": "ids must be a list of saved search ids"}), 400
    async with get_session() as session:
        rows = {
            r.id: r
            for r in (await session.execute(select(SavedSearch).where(_mine()))).scalars()
        }
        # Listed searches take positions 1..n in the order given; any not
        # listed keep their relative order after them.
        listed = [rows[i] for i in dict.fromkeys(ids) if i in rows]
        rest = sorted(
            (r for r in rows.values() if r not in listed), key=lambda r: (r.position, r.id),
        )
        for pos, row in enumerate(listed + rest, start=1):
            row.position = pos
        await session.commit()
    return "", 204


@saved_searches_bp.route("/<int:search_id>/opened", methods=["POST"])
async def opened_saved(search_id: int):
    async with get_session() as session:
        row = await _own(session, search_id)
        if row is None:
            return jsonify({"error": "no such saved search"}), 404
        row.last_opened_at = datetime.now(UTC)
        await session.commit()
    return "", 204
