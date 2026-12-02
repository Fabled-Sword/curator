"""Plural /api/artists endpoints — POST (find-or-create) +
autocomplete. GET /api/artists/directory (cursor-paginated
browse grid). The slug-routed singular /api/artist/<slug> blueprint
stays separate and unmodified."""

from quart import Blueprint, g, jsonify, request
from sqlalchemy import select

from ..capabilities import CURATE, allows
from ..extensions import get_session
from ..models import Artist, ItemRelease
from ..services import artist_profile, releases, visibility
from ..services.artist_directory_service import ArtistDirectoryService
from ..services.artist_service import ArtistService
from ..services.source_service import KNOWN_PLATFORMS

artists_bp = Blueprint("artists", __name__, url_prefix="/api/artists")


@artists_bp.route("", methods=["POST"])
async def create_or_get():
    body = await request.get_json()
    if not isinstance(body, dict):
        return jsonify({"error": "invalid_body"}), 400
    name = body.get("name", "")
    async with get_session() as session:
        svc = ArtistService(session)
        try:
            artist, created = await svc.find_or_create(name)
        except ValueError as exc:
            return jsonify({"error": "empty_name", "detail": str(exc)}), 400
    return jsonify({
        "id": artist.id, "name": artist.name, "slug": artist.slug,
        "created": created,
    }), 201


@artists_bp.route("/<int:artist_id>", methods=["PATCH"])
async def rename(artist_id: int):
    """Rename an artist's DISPLAY NAME. Name only — the slug and every
    on-disk path stay put, so this is instant and safe. Name is non-unique."""
    body = await request.get_json()
    if not isinstance(body, dict) or not isinstance(body.get("name"), str):
        return jsonify({"error": "invalid_body"}), 400
    async with get_session() as session:
        svc = ArtistService(session)
        try:
            artist = await svc.rename(artist_id, body["name"])
        except ValueError as exc:
            return jsonify({"error": "empty_name", "detail": str(exc)}), 400
        if artist is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify({"id": artist.id, "name": artist.name, "slug": artist.slug})


@artists_bp.route("/<int:artist_id>/profile", methods=["PUT"])
async def put_profile(artist_id: int):
    """Change the artist's profile: any of `bio`, `links` ([{label, url}]),
    `banner_image_id`, `avatar_image_id` (one of its pictures, or null) and
    `own_work`. Answers the profile as an editor sees it."""
    body = await request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "invalid_body"}), 400
    async with get_session() as session:
        artist = await session.get(Artist, artist_id)
        if artist is None:
            return jsonify({"error": "not_found"}), 404
        try:
            await artist_profile.save(session, artist, body)
        except artist_profile.ProfileError as exc:
            await session.rollback()
            return jsonify({"error": str(exc)}), 400
        await session.commit()
        return jsonify(await artist_profile.profile(session, artist, None))


@artists_bp.route("/autocomplete", methods=["GET"])
async def autocomplete():
    q = request.args.get("q") or ""
    try:
        limit = int(request.args.get("limit", "20"))
    except ValueError:
        return jsonify({"error": "invalid_limit"}), 400
    if limit < 1 or limit > 100:
        return jsonify({"error": "invalid_limit"}), 400
    async with get_session() as session:
        rows = await ArtistService(session).autocomplete(
            q, limit=limit, viewer=visibility.viewer_id(g.account),
        )
    return jsonify([
        {"id": a.id, "name": a.name, "slug": a.slug} for a in rows
    ])


@artists_bp.route("/names", methods=["GET"])
async def names():
    """Every artist, id + name + slug, alphabetical. For filter pickers that
    list artists before anything is typed; `autocomplete` deliberately returns
    nothing for an empty query."""
    async with get_session() as session:
        rows = await ArtistService(session).all_names(visibility.viewer_id(g.account))
    return jsonify([{"id": i, "name": n, "slug": s} for i, n, s in rows])


@artists_bp.route("/directory", methods=["GET"])
async def directory():
    """Cursor-paginated artists directory.

    Mirrors /api/tags/directory shape: { cards: [...], next_cursor }.
    """
    args = request.args

    cursor = args.get("cursor") or None
    q = args.get("q") or None
    platform = args.get("platform") or None
    limit_raw = args.get("limit", "60")

    try:
        limit = int(limit_raw)
    except ValueError:
        return jsonify({"error": "invalid_limit"}), 400
    if limit < 1 or limit > 200:
        return jsonify({"error": "invalid_limit"}), 400

    if platform is not None and platform not in KNOWN_PLATFORMS:
        return jsonify({"error": "unknown_platform"}), 400

    async with get_session() as session:
        svc = ArtistDirectoryService(session, visibility.viewer_id(g.account))
        try:
            page = await svc.list_artists(
                q=q, platform=platform, cursor=cursor, limit=limit,
            )
        except ValueError:
            # Service raises only on bad cursor (limit was validated above).
            return jsonify({"error": "invalid_cursor"}), 400

        # An editor sees who each artist is released to, for the card's line.
        if allows(g.account.role, g.account.can_tag, CURATE):
            released = await releases.releases_json(
                session, ItemRelease.artist_id, [c["id"] for c in page.cards],
            )
            for card in page.cards:
                card["releases"] = released[card["id"]]

    return jsonify({"cards": page.cards, "next_cursor": page.next_cursor})


# ---- who an artist's pictures are released to ---------------------------
#
# An artist's releases open every picture credited to it (image_record.
# artist_id) to their audiences from their dates: one group first, everyone
# signed in later. A picture kept from viewers stays hidden whatever they say.
# The release body is services/releases.py's.

# One bulk release names at most this many artists.
_MAX_ARTISTS_PER_RELEASE = 500


async def _release_answer(session, artist_ids: list[int], *, bulk: bool) -> dict:
    released = await releases.releases_json(session, ItemRelease.artist_id, artist_ids)
    if bulk:
        return {"artists": [{"id": i, "releases": released[i]} for i in artist_ids]}
    return {"releases": released[artist_ids[0]]}


async def _replace(artist_ids: list[int], entries, *, bulk: bool = False):
    async with get_session() as session:
        found = set((await session.execute(
            select(Artist.id).where(Artist.id.in_(artist_ids))
        )).scalars())
        if missing := [i for i in artist_ids if i not in found]:
            return jsonify({"error": "not_found", "detail": f"no such artist: {missing[0]}"}), 404
        try:
            wanted = await releases.parse_releases(session, entries, curates=True)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        for artist_id in artist_ids:
            await releases.replace_releases(
                session, ItemRelease.artist_id, artist_id, wanted, by=g.account.id,
            )
        await session.commit()
        return jsonify(await _release_answer(session, artist_ids, bulk=bulk))


@artists_bp.route("/<int:artist_id>/releases", methods=["GET"])
async def get_releases(artist_id: int):
    async with get_session() as session:
        if await session.get(Artist, artist_id) is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify(await _release_answer(session, [artist_id], bulk=False))


@artists_bp.route("/<int:artist_id>/releases", methods=["PUT"])
async def put_releases(artist_id: int):
    """`{releases}` replaces who the artist is released to."""
    body = await request.get_json(silent=True) or {}
    return await _replace([artist_id], body.get("releases", []))


@artists_bp.route("/releases", methods=["POST"])
async def release_many():
    """`{artist_ids, releases}` gives every named artist the same releases,
    replacing what each had: the artist list's bulk Release."""
    body = await request.get_json(silent=True) or {}
    ids = body.get("artist_ids")
    if (
        not isinstance(ids, list) or not ids or len(ids) > _MAX_ARTISTS_PER_RELEASE
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        return jsonify({
            "error": f"artist_ids must be a list of 1–{_MAX_ARTISTS_PER_RELEASE} artist ids",
        }), 400
    return await _replace(list(dict.fromkeys(ids)), body.get("releases", []), bulk=True)


# ---- merging one creator's two artists ----------------------------------


def _merge_target(body_or_args) -> int | None:
    v = body_or_args.get("into")
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


@artists_bp.route("/<int:artist_id>/merge-preview", methods=["GET"])
async def merge_preview(artist_id: int):
    """What merging this artist into `?into=<id>` would move."""
    from ..services.artist_merge import ArtistMergeError, ArtistMergeService

    into = _merge_target(request.args)
    if into is None:
        return jsonify({"error": "into must be an artist id"}), 400
    async with get_session() as session:
        try:
            out = await ArtistMergeService(session).preview(artist_id, into)
        except ArtistMergeError as exc:
            return jsonify({"error": str(exc)}), 404 if "not found" in str(exc) else 400
    return jsonify(out)


@artists_bp.route("/<int:artist_id>/merge", methods=["POST"])
async def merge(artist_id: int):
    """Merge this artist into `{"into": <id>}`: everything it holds moves
    there, its name becomes an alias of that artist, and it is deleted."""
    from ..services.artist_merge import ArtistMergeError, ArtistMergeService

    body = await request.get_json(silent=True) or {}
    into = _merge_target(body)
    if into is None:
        return jsonify({"error": "into must be an artist id"}), 400
    async with get_session() as session:
        try:
            out = await ArtistMergeService(session).merge(artist_id, into)
        except ArtistMergeError as exc:
            return jsonify({"error": str(exc)}), 404 if "not found" in str(exc) else 400
        await session.commit()
    return jsonify(out)


@artists_bp.route("/<int:artist_id>/aliases", methods=["GET"])
async def aliases(artist_id: int):
    """The other names an import files under this artist."""
    from sqlalchemy import select

    from ..models import ArtistAlias

    async with get_session() as session:
        rows = (await session.execute(
            select(ArtistAlias.key, ArtistAlias.name)
            .where(ArtistAlias.artist_id == artist_id).order_by(ArtistAlias.name)
        )).all()
    return jsonify([{"key": k, "name": n} for k, n in rows])


@artists_bp.route("/<int:artist_id>/aliases/<key>", methods=["DELETE"])
async def remove_alias(artist_id: int, key: str):
    from sqlalchemy import delete

    from ..models import ArtistAlias

    async with get_session() as session:
        res = await session.execute(
            delete(ArtistAlias).where(ArtistAlias.artist_id == artist_id, ArtistAlias.key == key)
        )
        await session.commit()
    if not res.rowcount:
        return jsonify({"error": "not_found"}), 404
    return jsonify({"ok": True})


@artists_bp.route("/duplicates", methods=["GET"])
async def duplicates():
    """Pairs of artists that may be one creator: `certain` (they hold the same
    posts) and `alike` (their names fold alike)."""
    from ..services.artist_duplicates import ArtistDuplicateService

    async with get_session() as session:
        return jsonify(await ArtistDuplicateService(session).find())


@artists_bp.route("/duplicates/dismiss", methods=["POST"])
async def dismiss_duplicate():
    """Remember that `{"a": id, "b": id}` are different artists, so the pair
    leaves the possible-duplicates list."""
    from ..services.artist_duplicates import ArtistDuplicateService

    body = await request.get_json(silent=True) or {}
    a, b = _merge_target({"into": body.get("a")}), _merge_target({"into": body.get("b")})
    if a is None or b is None:
        return jsonify({"error": "a and b must be artist ids"}), 400
    async with get_session() as session:
        try:
            await ArtistDuplicateService(session).dismiss(a, b)
        except LookupError as exc:
            return jsonify({"error": str(exc)}), 404
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        await session.commit()
    return jsonify({"ok": True})


# -- Remove posts by chosen posters ------------------------------------


@artists_bp.route("/<int:artist_id>/posters", methods=["GET"])
async def posters(artist_id: int):
    """Who the artist's post records name as the poster, with post counts."""
    from ..services import post_author_cleanup as cleanup

    async with get_session() as session:
        try:
            out = await session.run_sync(lambda s: cleanup.posters(s, artist_id=artist_id))
        except LookupError:
            return jsonify({"error": "not_found"}), 404
    return jsonify(out)


async def _poster_preview(artist_id: int, keys):
    from ..services import post_author_cleanup as cleanup

    async with get_session() as session:
        return await session.run_sync(
            lambda s: cleanup.preview(s, artist_id=artist_id, keys=keys)
        )


@artists_bp.route("/<int:artist_id>/posters/preview", methods=["GET"])
async def posters_preview(artist_id: int):
    """What removing the posts by `?poster=<key>` (repeatable) would delete.
    Nothing is touched."""
    from ..services import post_author_cleanup as cleanup

    try:
        out = await _poster_preview(artist_id, request.args.getlist("poster"))
    except LookupError:
        return jsonify({"error": "not_found"}), 404
    except cleanup.PostAuthorCleanupError as exc:
        return jsonify({"error": str(exc)}), 400
    out["confirm_token"] = cleanup.confirm_token(out)
    return jsonify(out)


@artists_bp.route("/<int:artist_id>/posters/remove", methods=["POST"])
async def posters_remove(artist_id: int):
    """Delete the posts by `{"posters": [<key>, ...]}`. `confirm` must be the
    token of the preview the person saw; a changed choice, or posts that
    arrived since, change the token."""
    from ..locations import CONTENT_ROOT
    from ..services import post_author_cleanup as cleanup

    body = await request.get_json(silent=True) or {}
    keys = body.get("posters")
    if not isinstance(keys, list):
        return jsonify({"error": "posters must be a list of poster keys"}), 400
    try:
        projection = await _poster_preview(artist_id, keys)
    except LookupError:
        return jsonify({"error": "not_found"}), 404
    except cleanup.PostAuthorCleanupError as exc:
        return jsonify({"error": str(exc)}), 400
    expected = cleanup.confirm_token(projection)
    if body.get("confirm") != expected:
        return jsonify({"error": "confirm_mismatch", "expected": expected}), 409
    async with get_session() as session:
        out = await session.run_sync(lambda s: cleanup.apply(
            s, artist_id=artist_id, keys=keys, content_root=CONTENT_ROOT,
        ))
    return jsonify(out)
