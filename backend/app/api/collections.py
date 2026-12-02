"""Collections API: named groups of pictures with no creator (models.collection).

  GET    /api/collections                      yours, and those shared with you
  POST   /api/collections                      {name, description?} → 201, yours
  GET    /api/collections/<id>
  GET    /api/collections/of-image/<image_id>  {collection_ids} you see the picture in
  PATCH  /api/collections/<id>                 {name?, description?}: owner or editor
  DELETE /api/collections/<id>                 owner; the pictures stay in the library
  POST   /api/collections/<id>/images          {image_ids} adds them: owner or editor
  POST   /api/collections/<id>/images/remove   {image_ids} takes them out: owner or editor
  GET    /api/collections/<id>/sharing         its editors and releases: owner
  PUT    /api/collections/<id>/sharing         {editors, releases} replaces both: owner

Each answer carries `access` ("owner", "edit" or "view") and `owner`. The
owner's own answer also carries `shared`: who it is released to and from when,
and how many editors it has. A collection the caller can't see is 404, the
same as one that doesn't exist (services/sharing.py decides).

Sharing (`PUT …/sharing`): `editors` is a list of `{user_id}`, `{username}` or
`{group_id}`; `releases` a list of the same, or `{everyone: true}`, each with
an optional `available_from` (ISO 8601; absent or null means now). Releasing
to a group or to everyone, and naming a group as editor, needs `curate`: an
account that only views shares with chosen accounts.

A collection's cover is the picture most recently added to it.
"""

from quart import Blueprint, g, jsonify, request
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..capabilities import CURATE, allows
from ..extensions import get_session
from ..models import (
    AccountGroup,
    Collection,
    CollectionEditor,
    ImageRecord,
    ItemRelease,
    UserAccount,
    collection_image,
)
from ..models.collection import MAX_COLLECTION_NAME, free_slug, slug_base
from ..services import releases, sharing, visibility
from ..services.gallery_service import thumbnail_url

collections_bp = Blueprint("collections", __name__, url_prefix="/api/collections")

# One add or remove carries at most this many pictures — a gallery selection,
# not the whole library in one request.
MAX_IMAGES_PER_CALL = 5000
_MAX_DESCRIPTION = 2000


def _clean_name(raw) -> str:
    name = " ".join(raw.split()) if isinstance(raw, str) else ""
    if not 0 < len(name) <= MAX_COLLECTION_NAME:
        raise ValueError(f"name must be 1–{MAX_COLLECTION_NAME} characters")
    return name


def _clean_description(raw) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("description must be text")
    text = raw.strip()
    if len(text) > _MAX_DESCRIPTION:
        raise ValueError(f"description is at most {_MAX_DESCRIPTION} characters")
    return text or None


def _image_ids(body) -> list[int]:
    ids = body.get("image_ids") if isinstance(body, dict) else None
    if (
        not isinstance(ids, list) or not ids
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        raise ValueError("image_ids must be a non-empty list of picture ids")
    if len(ids) > MAX_IMAGES_PER_CALL:
        raise ValueError(f"at most {MAX_IMAGES_PER_CALL} pictures per request")
    return list(dict.fromkeys(ids))


async def _name_taken(
    session, name: str, except_id: int | None = None, owner: int | None = None,
) -> bool:
    """Whether the owner (the caller, unless named) already has another
    collection by this name."""
    stmt = select(Collection.id).where(
        func.lower(Collection.name) == name.lower(),
        Collection.user_id == (g.account.id if owner is None else owner),
    )
    if except_id is not None:
        stmt = stmt.where(Collection.id != except_id)
    return (await session.execute(stmt)).first() is not None


async def _unique_slug(session, name: str, except_id: int | None = None) -> str:
    """The collection's folder name: its slug, with -2, -3… when another
    collection already has it ("Memes!" and "Memes?" both slug to memes)."""
    base = slug_base(name)
    stmt = select(Collection.slug).where(Collection.slug.like(f"{base}%"))
    if except_id is not None:
        stmt = stmt.where(Collection.id != except_id)
    return free_slug(base, set((await session.execute(stmt)).scalars()))


async def _shared(session, ids: list[int]) -> dict[int, dict]:
    """For the owner's own collections: who each is released to and from
    when, earliest first, and how many editors it has."""
    released = await releases.releases_json(session, ItemRelease.collection_id, ids)
    out = {cid: {"releases": released[cid], "editors": 0} for cid in ids}
    if ids:
        counts = await session.execute(
            select(CollectionEditor.collection_id, func.count())
            .where(CollectionEditor.collection_id.in_(ids))
            .group_by(CollectionEditor.collection_id)
        )
        for cid, n in counts:
            out[cid]["editors"] = int(n)
    return out


async def _summaries(session, ids: list[int] | None = None) -> list[dict]:
    """The caller's collections and those shared with them, with picture
    count, cover, owner and the caller's access, in name order."""
    uid = g.account.id
    # Count and cover only the pictures the caller can see, so a collection
    # shared by a viewer shows each reader what that reader may see.
    viewer = visibility.viewer_id(g.account)
    counts = visibility.scope(
        select(collection_image.c.collection_id, func.count().label("n"))
        .join(ImageRecord, ImageRecord.id == collection_image.c.image_record_id),
        viewer,
    ).group_by(collection_image.c.collection_id).subquery()
    stmt = (
        select(Collection, func.coalesce(counts.c.n, 0), UserAccount.username)
        .outerjoin(counts, counts.c.collection_id == Collection.id)
        .outerjoin(UserAccount, UserAccount.id == Collection.user_id)
        .where(sharing.collection_readable(uid))
        .order_by(func.lower(Collection.name), Collection.id)
    )
    if ids is not None:
        stmt = stmt.where(Collection.id.in_(ids))
    rows = (await session.execute(stmt)).all()
    if not rows:
        return []
    # The cover: each collection's most recently added picture.
    latest = visibility.scope(
        select(
            collection_image.c.collection_id,
            collection_image.c.image_record_id,
            func.row_number().over(
                partition_by=collection_image.c.collection_id,
                order_by=(
                    collection_image.c.added_at.desc(),
                    collection_image.c.image_record_id.desc(),
                ),
            ).label("rn"),
        )
        .join(ImageRecord, ImageRecord.id == collection_image.c.image_record_id)
        .where(collection_image.c.collection_id.in_([c.id for c, _, _ in rows])),
        viewer,
    ).subquery()
    covers = {
        cid: (img_id, thumbnail_url(thumb, sha, mime))
        for cid, img_id, thumb, sha, mime in (await session.execute(
            select(
                latest.c.collection_id, ImageRecord.id, ImageRecord.thumbnail_path,
                ImageRecord.sha256, ImageRecord.mime,
            )
            .join(ImageRecord, ImageRecord.id == latest.c.image_record_id)
            .where(latest.c.rn == 1)
        )).all()
    }
    access = await sharing.accesses(session, [c.id for c, _, _ in rows], uid)
    shared = await _shared(session, [c.id for c, _, _ in rows if c.user_id == uid])
    out = []
    for c, n, owner in rows:
        cover = covers.get(c.id)
        row = {
            "id": c.id, "name": c.name, "slug": c.slug, "description": c.description,
            "count": int(n),
            "cover": {"id": cover[0], "thumbnail_url": cover[1]} if cover else None,
            "owner": {"id": c.user_id, "username": owner},
            "access": access.get(c.id, "view"),
        }
        if c.id in shared:
            row["shared"] = shared[c.id]
        out.append(row)
    return out


async def _one(session, collection_id: int) -> dict | None:
    rows = await _summaries(session, [collection_id])
    return rows[0] if rows else None


_ALLOWED = {
    "owner": {"view", "edit", "owner"},
    "edit": {"view", "edit"},
    "view": {"view"},
}


async def _gate(session, collection_id: int, need: str):
    """None when the caller may do what `need` ("view", "edit" or "owner")
    asks of the collection, or the error answer: 404 when they can't see it
    at all, 403 when they can see it but not do this."""
    have = await sharing.access(session, collection_id, g.account.id)
    if have is None:
        return jsonify({"error": "no such collection"}), 404
    if need not in _ALLOWED[have]:
        detail = (
            "only its owner can do that" if need == "owner" else "it was shared with you to view"
        )
        return jsonify({"error": "not_yours", "detail": detail}), 403
    return None


@collections_bp.route("", methods=["GET"])
async def list_collections():
    async with get_session() as session:
        return jsonify(await _summaries(session))


@collections_bp.route("", methods=["POST"])
async def create_collection():
    body = await request.get_json(silent=True) or {}
    try:
        name = _clean_name(body.get("name"))
        description = _clean_description(body.get("description"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if await _name_taken(session, name):
            return jsonify({"error": f"a collection named “{name}” already exists"}), 409
        row = Collection(
            name=name, slug=await _unique_slug(session, name), description=description,
            user_id=g.account.id,
        )
        session.add(row)
        await session.commit()
        return jsonify(await _one(session, row.id)), 201


@collections_bp.route("/of-image/<int:image_id>", methods=["GET"])
async def collections_of_image(image_id: int):
    """The ids of the collections one picture is in, for the image viewer.
    A picture the caller can't see is 404."""
    async with get_session() as session:
        if not await visibility.can_see_image(
            session, image_id, visibility.viewer_id(g.account),
        ):
            return jsonify({"error": "not_found"}), 404
        ids = (await session.execute(
            select(collection_image.c.collection_id)
            .join(Collection, Collection.id == collection_image.c.collection_id)
            .where(
                collection_image.c.image_record_id == image_id,
                sharing.collection_readable(g.account.id),
            )
            .order_by(collection_image.c.collection_id)
        )).scalars().all()
    return jsonify({"collection_ids": list(ids)})


@collections_bp.route("/<int:collection_id>", methods=["GET"])
async def get_collection(collection_id: int):
    async with get_session() as session:
        found = await _one(session, collection_id)
    if found is None:
        return jsonify({"error": "no such collection"}), 404
    return jsonify(found)


@collections_bp.route("/<int:collection_id>", methods=["PATCH"])
async def update_collection(collection_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "edit")) is not None:
            return refused
        row = await session.get(Collection, collection_id)
        try:
            if "name" in body:
                name = _clean_name(body["name"])
                if await _name_taken(session, name, except_id=row.id, owner=row.user_id):
                    return jsonify({"error": f"a collection named “{name}” already exists"}), 409
                row.name = name
            if "description" in body:
                row.description = _clean_description(body["description"])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        # The slug stays as it was: it names the library folder that pictures
        # imported into the collection already live in.
        await session.commit()
        return jsonify(await _one(session, row.id))


@collections_bp.route("/<int:collection_id>", methods=["DELETE"])
async def delete_collection(collection_id: int):
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "owner")) is not None:
            return refused
        row = await session.get(Collection, collection_id)
        await session.delete(row)
        await session.commit()
    return "", 204


@collections_bp.route("/<int:collection_id>/images", methods=["POST"])
async def add_images(collection_id: int):
    try:
        ids = _image_ids(await request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "edit")) is not None:
            return refused
        # Only pictures the caller can see go in; the rest count as unknown.
        known = list((await session.execute(visibility.scope(
            select(ImageRecord.id).where(ImageRecord.id.in_(ids)),
            visibility.viewer_id(g.account),
        ))).scalars())
        added = 0
        if known:
            result = await session.execute(
                pg_insert(collection_image)
                .values([{"collection_id": collection_id, "image_record_id": i} for i in known])
                .on_conflict_do_nothing()
                .returning(collection_image.c.image_record_id)
            )
            added = len(result.all())
        await session.commit()
        found = await _one(session, collection_id)
    return jsonify({"added": added, "unknown": len(ids) - len(known), "collection": found})


@collections_bp.route("/<int:collection_id>/images/remove", methods=["POST"])
async def remove_images(collection_id: int):
    try:
        ids = _image_ids(await request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "edit")) is not None:
            return refused
        result = await session.execute(
            delete(collection_image)
            .where(
                collection_image.c.collection_id == collection_id,
                collection_image.c.image_record_id.in_(ids),
            )
            .returning(collection_image.c.image_record_id)
        )
        removed = len(result.all())
        await session.commit()
        found = await _one(session, collection_id)
    return jsonify({"removed": removed, "collection": found})


def _curates() -> bool:
    return allows(g.account.role, g.account.can_tag, CURATE)


async def _sharing_json(session, collection_id: int) -> dict:
    editors = await session.execute(
        select(CollectionEditor.user_id, UserAccount.username,
               CollectionEditor.group_id, AccountGroup.name)
        .outerjoin(UserAccount, UserAccount.id == CollectionEditor.user_id)
        .outerjoin(AccountGroup, AccountGroup.id == CollectionEditor.group_id)
        .where(CollectionEditor.collection_id == collection_id)
        .order_by(CollectionEditor.id)
    )
    released = await releases.releases_json(session, ItemRelease.collection_id, [collection_id])
    return {
        "editors": [releases.who_json(*row) for row in editors],
        "releases": released[collection_id],
    }


@collections_bp.route("/<int:collection_id>/sharing", methods=["GET"])
async def get_sharing(collection_id: int):
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "owner")) is not None:
            return refused
        return jsonify(await _sharing_json(session, collection_id))


@collections_bp.route("/<int:collection_id>/sharing", methods=["PUT"])
async def put_sharing(collection_id: int):
    """Replace who may change the collection and who it is released to. The
    same audience named twice keeps its earliest date; the owner naming
    themselves is ignored, since they already have it."""
    body = await request.get_json(silent=True) or {}
    editors_in, releases_in = body.get("editors", []), body.get("releases", [])
    if not isinstance(editors_in, list) or not isinstance(releases_in, list):
        return jsonify({"error": "editors and releases must be lists"}), 400
    async with get_session() as session:
        if (refused := await _gate(session, collection_id, "owner")) is not None:
            return refused
        me = g.account.id
        try:
            editors: set[releases.Audience] = set()
            for entry in editors_in:
                audience = await releases.parse_audience(
                    session, entry, curates=_curates(), everyone_ok=False,
                )
                if audience != ("account", me):
                    editors.add(audience)
            released = await releases.parse_releases(
                session, releases_in, curates=_curates(), besides=me,
            )
        except releases.NotAllowedError as exc:
            return jsonify({"error": "not_yours", "detail": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        await session.execute(
            delete(CollectionEditor).where(CollectionEditor.collection_id == collection_id))
        for kind, ident in sorted(editors):
            session.add(CollectionEditor(
                collection_id=collection_id,
                user_id=ident if kind == "account" else None,
                group_id=ident if kind == "group" else None,
            ))
        await releases.replace_releases(
            session, ItemRelease.collection_id, collection_id, released, by=me,
        )
        await session.commit()
        return jsonify({
            **await _sharing_json(session, collection_id),
            "collection": await _one(session, collection_id),
        })
