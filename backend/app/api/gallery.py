"""Gallery API: cursor scroll, timeline, jump, image detail, facets, share copies."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quart import Blueprint, Response, g, jsonify, request, send_file
from sqlalchemy import delete, select, update
from sqlalchemy.orm import aliased

from ..extensions import get_session
from ..models import (
    Artist,
    ImageRecord,
    ImportSettings,
    MLSettings,
    Post,
    PresentationReview,
    Tag,
    TagSuggestionRejection,
    TaskRun,
)
from ..models.tag import image_tag
from ..services import picture_lookup, sharing, visibility
from ..services.gallery_service import GalleryService, image_url, thumbnail_url
from ..services.ml import text_encoder
from ..services.share_copy import (
    BYTES_PER_MB,
    MAX_ZIP_IMAGES,
    ZipStream,
    content_disposition,
    open_zip,
    original_ext,
    render_share_copy,
    share_stem,
    unique_name,
)

gallery_bp = Blueprint("gallery", __name__, url_prefix="/api/gallery")


@gallery_bp.before_request
async def _only_collections_you_can_see():
    """A gallery filtered to a collection answers only for someone who can see
    that collection (services/sharing.py); to anyone else it is 404, as if it
    didn't exist. A malformed id is left for parse_filters to refuse."""
    raw = request.args.get("collection_id", "")
    account = getattr(g, "account", None)
    if not raw.isdigit() or account is None:
        return None
    async with get_session() as session:
        if await sharing.access(session, int(raw), account.id) is None:
            return jsonify({"error": "no such collection"}), 404
    return None


def _image_json(i):
    """Serialize a GalleryImage for the scroll/similar list responses."""
    return {
        "id": i.id,
        "sha256": i.sha256,
        "mime": i.mime,
        "width": i.width,
        "height": i.height,
        "created_at": i.created_at.isoformat(),
        "posted_at": i.posted_at.isoformat() if i.posted_at else None,
        "thumbnail_url": i.thumbnail_url,
        "artist": i.artist,
        "post_id": i.post_id,
        "stack_ids": list(i.stack_ids),
        "variant_ids": list(i.variant_ids),
        "is_new": i.is_new,
    }


def _parse_date(raw):
    """Parse a YYYY-MM-DD query value to a UTC midnight datetime, or None.
    Raises ValueError (→ 400) on a malformed value."""
    if not raw:
        return None
    return datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=UTC)


def parse_filters(args=None):
    """Parse the composable gallery filters from query args (the request's,
    or `args`, a MultiDict of the same keys — a saved search's stored query),
    returning ``(filters_dict, sort)``. Raises ValueError (→ 400) on malformed
    ids/dates.

    The structured tag filter is AND-of-OR plus exclusions:
    - `tag_id` accepts a single id or a comma-separated list — all ANDed
      (the include common case; back-compat).
    - `tag_or` is REPEATABLE; each instance is a comma-separated OR-group, and
      the image must match at least one tag from EACH group (groups ANDed).
    - `tag_not` is a comma-separated exclude list (image must carry none).

    `media` is image|video; `sort` is newest|oldest|posted_new|posted_old
    (default posted_new); `platform` selects one
    platform (or the UNSOURCED_PLATFORM sentinel); `untagged`/`no_artist` are
    boolean flags; `date_from`/`date_to` are inclusive calendar-day bounds
    (date_to is widened by a day so the whole day is covered by the service's
    half-open `< date_to`)."""
    if args is None:
        args = request.args
    tag_raw = args.get("tag_id")
    tag_ids = (
        [int(x) for x in tag_raw.split(",") if x.strip()] if tag_raw else None
    ) or None
    tag_or_groups = [
        grp for raw in args.getlist("tag_or")
        if (grp := [int(x) for x in raw.split(",") if x.strip()])
    ] or None
    not_raw = args.get("tag_not")
    tag_exclude = (
        [int(x) for x in not_raw.split(",") if x.strip()] if not_raw else None
    ) or None
    post_id_raw = args.get("post_id")
    post_id = int(post_id_raw) if post_id_raw else None
    artist_id_raw = args.get("artist_id")
    artist_id = int(artist_id_raw) if artist_id_raw else None
    # A collection (models.collection): only pictures in it.
    collection_raw = args.get("collection_id")
    collection_id = int(collection_raw) if collection_raw else None
    media = args.get("media")
    media_type = media if media in ("image", "video") else None
    # newest/oldest key off effective_date (primary post / download); posted_new/
    # posted_old off earliest_post_date (original publish across all posts). The
    # default is posted_new so the grid leads with original publish date, not the
    # download/repost the primary post points at.
    sort = args.get("sort")
    sort = sort if sort in ("newest", "oldest", "posted_new", "posted_old") else "posted_new"
    platform = args.get("platform") or None
    untagged = args.get("untagged") in ("1", "true", "yes")
    no_artist = args.get("no_artist") in ("1", "true", "yes")
    # Show the presentation chrome (banner / editor screenshot) that the default
    # gallery hides — the Hidden view sets this.
    include_hidden = args.get("include_hidden") in ("1", "true", "yes")
    date_from = _parse_date(args.get("date_from"))
    date_to = _parse_date(args.get("date_to"))
    if date_to is not None:
        date_to += timedelta(days=1)  # inclusive of the date_to calendar day
    # Words read in the picture (services/ml/picture_text): every word must
    # appear in its text.
    words = " ".join((args.get("words") or "").split())[:200] or None
    filters = {
        "tag_ids": tag_ids, "post_id": post_id, "artist_id": artist_id,
        "media_type": media_type,
        "tag_or_groups": tag_or_groups, "tag_exclude": tag_exclude,
        "platform": platform,
        "untagged": untagged, "no_artist": no_artist,
        "date_from": date_from, "date_to": date_to,
        "include_hidden": include_hidden,
        "collection_id": collection_id,
        "words": words,
    }
    return filters, sort


@gallery_bp.route("/scroll", methods=["GET"])
async def scroll():
    cursor = request.args.get("cursor") or None
    try:
        limit = int(request.args.get("limit", "50"))
        filters, sort = parse_filters()
    except ValueError:
        return jsonify({"error": "invalid filter or limit parameter"}), 400

    # stack=1 folds each post's pictures into one tile (the gallery's
    # "Stack posts" switch); a post's own view is never stacked.
    stacked = request.args.get("stack") in ("1", "true", "yes")
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        fetch = svc.scroll_stacks if stacked else svc.scroll
        try:
            page = await fetch(
                cursor=cursor, limit=limit, sort=sort, **filters,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    return jsonify(
        {
            "images": [_image_json(i) for i in page.images],
            "next_cursor": page.next_cursor,
            "date_groups": [
                {"year": y, "month": m, "image_ids": ids} for y, m, ids in page.date_groups
            ],
        }
    )


@gallery_bp.route("/similar", methods=["GET"])
async def similar():
    """Visual "more like this": images ranked by cosine distance to the
    `similar_to` image's embedding. Composes with the scope filters (AND) but
    ignores post_id and sort. Bounded top-N, no cursor."""
    try:
        similar_to = int(request.args["similar_to"])
        limit = int(request.args.get("limit", "100"))
        filters, _sort = parse_filters()
    except (KeyError, ValueError):
        return jsonify({"error": "similar_to query param required"}), 400
    # Explore passes exclude_wip=1 to also drop work-in-progress from the
    # rabbit-hole; the gallery's own "similar" button omits it (keeps wip).
    exclude_wip = request.args.get("exclude_wip") in ("1", "true", "True")
    # Explore reach: 0 = nearest (gallery default), →1 reaches into farther
    # distance bands so the walk can escape a dense cluster. exclude_ids = the
    # breadcrumb, so already-walked images aren't re-served as neighbours.
    try:
        reach = max(0.0, min(1.0, float(request.args.get("reach", "0"))))
    except ValueError:
        reach = 0.0
    exclude_ids = [
        int(x) for x in request.args.get("exclude_ids", "").split(",")
        if x.strip().isdigit()
    ] or None
    # post_id is the exclusive post-detail view — not a similarity scope.
    # include_hidden is a gallery-browse flag; similar() has its OWN presentation
    # exclusion (a similarity-quality concern), so drop it here.
    scope = {
        k: v for k, v in filters.items() if k not in ("post_id", "include_hidden")
    }
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        try:
            images = await svc.similar(
                image_id=similar_to, limit=limit, exclude_wip=exclude_wip,
                reach=reach, exclude_ids=exclude_ids, **scope)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    if images is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(
        {
            "images": [_image_json(i) for i in images],
            "next_cursor": None,
            "date_groups": [],
        }
    )


# ---- search by description (services/ml/text_encoder.py) --------------------

_FETCH_SEARCH_MODEL = "backend.app.tasks.maintenance.fetch_search_model"


def _describe_status(model_name: str) -> dict:
    """Whether description search can run for `model_name`: supported, and
    every file it needs on disk. Reads the file system only."""
    supported = text_encoder.supported(model_name)
    missing = text_encoder.missing_files(model_name)
    return {
        "model": model_name, "supported": supported, "missing": missing,
        "ready": supported and not missing,
    }


async def _describe_state() -> dict:
    async with get_session() as session:
        settings = await MLSettings.load(session)
        model_name = settings.embedder_model_name
        enabled = settings.describe_search_enabled
        fetching = (await session.execute(
            select(TaskRun.id).where(
                TaskRun.task_name == _FETCH_SEARCH_MODEL, TaskRun.status == "running",
            ).limit(1)
        )).scalar_one_or_none() is not None
    state = await asyncio.to_thread(_describe_status, model_name)
    return {**state, "enabled": enabled, "fetching": fetching}


_TURNED_OFF = "search by description is turned off in Settings"


@gallery_bp.route("/describe/status", methods=["GET"])
async def describe_status():
    """Whether search by description is switched on and ready, and if not,
    what's missing and whether the download is running."""
    return jsonify(await _describe_state())


@gallery_bp.route("/describe/setup", methods=["POST"])
async def describe_setup():
    """Start the download of the files search by description needs. Started
    only by the user, from Settings or the gallery; it shows in Activity.
    409 while the feature is switched off."""
    state = await _describe_state()
    if not state["enabled"]:
        return jsonify({"error": _TURNED_OFF, **state}), 409
    if not state["supported"]:
        return jsonify({"error": "search by description needs a SigLIP 2 model", **state}), 409
    if state["ready"] or state["fetching"]:
        return jsonify(state)
    from ..tasks.maintenance import fetch_search_model

    fetch_search_model.delay()
    return jsonify({**state, "fetching": True}), 202


@gallery_bp.route("/describe", methods=["GET"])
async def describe():
    """Search by description: `q` is what the picture shows, in plain words.
    Pictures come back ranked by how well they match, best first, composed
    with the usual filters. Bounded top-N (`limit`, default 200), no cursor.

    409 with the status when the feature is switched off or the model files
    aren't downloaded yet; 503 when the text encoder doesn't answer."""
    q = (request.args.get("q") or "").strip()
    if not q or len(q) > 200:
        return jsonify({"error": "q must be 1 to 200 characters"}), 400
    try:
        limit = int(request.args.get("limit", "200"))
        filters, _sort = parse_filters()
    except ValueError:
        return jsonify({"error": "bad filter parameter"}), 400
    scope = {k: v for k, v in filters.items() if k != "post_id"}
    state = await _describe_state()
    if not state["enabled"]:
        return jsonify({"error": _TURNED_OFF, **state}), 409
    if not state["ready"]:
        return jsonify({"error": "search by description needs its model files", **state}), 409
    try:
        vector = await asyncio.to_thread(text_encoder.encode_text, state["model"], q)
    except text_encoder.TextEncoderError as exc:
        status = 409 if exc.code in ("missing_files", "unsupported") else 503
        return jsonify({"error": str(exc), **state}), status
    except OSError:
        return jsonify({"error": "the text encoder didn't answer"}), 503
    async with get_session() as session:
        try:
            svc = GalleryService(session, visibility.viewer_id(g.account))
            images = await svc.describe(vector, limit=limit, **scope)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify({
        "images": [_image_json(i) for i in images],
        "next_cursor": None,
        "date_groups": [],
    })


# How many closest-looking pictures a lookup shows.
_LOOKS_LIKE_LIMIT = 24


async def _looks_like(
    data: bytes, uid: int | None, exclude: set[int],
) -> tuple[list | None, str | None]:
    """The library's closest-looking pictures to the one in `data`, or None
    and the reason they can't be found: it needs search by description
    switched on and its model's files, including the image half's."""
    state = await _describe_state()
    if not state["enabled"]:
        return None, _TURNED_OFF
    missing = await asyncio.to_thread(text_encoder.missing_image_files, state["model"])
    if not state["supported"] or missing:
        return None, "the search model's files aren't downloaded (Settings → Features → Search)"
    try:
        vector = await asyncio.to_thread(text_encoder.encode_image, state["model"], data)
    except text_encoder.TextEncoderError as exc:
        return None, str(exc)
    except OSError:
        return None, "the search helper didn't answer"
    async with get_session() as session:
        images = await GalleryService(session, uid).describe(vector, limit=_LOOKS_LIKE_LIMIT)
    return [_image_json(i) for i in images if i.id not in exclude], None


@gallery_bp.route("/lookup", methods=["POST"])
async def lookup():
    """Find a picture you already have: post it as the multipart field
    `file`. The answer is the library's pictures with the same file, its near
    copies, and (when search by description is ready) the closest-looking
    ones, each only from what the account sees. Nothing of the file is kept
    (services/picture_lookup.py). Quart refuses a body over 16 MB with 413."""
    files = await request.files
    upload = files.get("file")
    if upload is None:
        return jsonify({"error": "send the picture as the multipart field 'file'"}), 400
    data = upload.read()
    if not data:
        return jsonify({"error": "the file is empty"}), 400
    uid = visibility.viewer_id(g.account)
    phash_hex, width, height = await asyncio.to_thread(picture_lookup.read_picture, data)
    async with get_session() as session:
        finder = picture_lookup.PictureLookup(session, uid)
        exact = await finder.exact(data)
        near = await finder.near(phash_hex, exclude={p["id"] for p in exact})
    looks_like, unavailable = None, None
    if phash_hex is None:
        unavailable = "that file isn't a picture Curator can read"
    else:
        found = {p["id"] for p in exact} | {p["id"] for p in near}
        looks_like, unavailable = await _looks_like(data, uid, found)
    return jsonify({
        "file": {"width": width, "height": height, "is_picture": phash_hex is not None},
        "exact": exact,
        "near": near,
        "looks_like": looks_like,
        "looks_like_unavailable": unavailable,
    })


@gallery_bp.route("/timeline", methods=["GET"])
async def timeline():
    try:
        filters, _sort = parse_filters()
    except ValueError:
        return jsonify({"error": "invalid filter parameter"}), 400
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        try:
            buckets = await svc.timeline(**filters)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify(
        [{"year": b.year, "month": b.month, "count": b.count} for b in buckets]
    )


@gallery_bp.route("/facets", methods=["GET"])
async def facets():
    try:
        filters, _sort = parse_filters()
    except ValueError:
        return jsonify({"error": "invalid filter parameter"}), 400
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        try:
            f = await svc.facets(**filters)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify(
        {
            "total": f.total,
            "platforms": f.platforms,
            "untagged": f.untagged,
            "no_artist": f.no_artist,
            "date_min": f.date_min.isoformat() if f.date_min else None,
            "date_max": f.date_max.isoformat() if f.date_max else None,
        }
    )


@gallery_bp.route("/related-tags", methods=["GET"])
async def related_tags():
    """Tags that turn up in the current filter's results far more often than in
    the library: one click narrows the gallery to one of them."""
    try:
        filters, _sort = parse_filters()
    except ValueError:
        return jsonify({"error": "invalid filter parameter"}), 400
    async with get_session() as session:
        try:
            svc = GalleryService(session, visibility.viewer_id(g.account))
            rel = await svc.related_tags(**filters)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify({
        "tags": [
            {"id": t.id, "name": t.name, "kind": t.kind, "count": t.count}
            for t in rel.tags
        ],
        "counted": rel.counted,
        "sampled": rel.sampled,
    })


@gallery_bp.route("/jump", methods=["GET"])
async def jump():
    try:
        year = int(request.args["year"])
        month = int(request.args["month"])
        filters, sort = parse_filters()
    except (KeyError, ValueError):
        return jsonify({"error": "year and month query params required"}), 400
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        try:
            cursor = await svc.jump_cursor(
                year=year, month=month, sort=sort, **filters,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify({"cursor": cursor})


# -- Hidden-view review: auto-hidden chrome flagged "also looks like
#    content", surfaced in the gallery's Show-hidden review strip. -----------
@gallery_bp.route("/hidden-review", methods=["GET"])
async def hidden_review():
    """Unresolved system-tag auto-apply review flags (chrome + process),
    most-concerning first (highest content score) — for the review strip. `mode`
    tells the client whether the flagged tag hid the image ('chrome') or left it
    visible ('process'), which decides the resolve labels (un-hide vs remove-tag)."""
    ptag = aliased(Tag)
    ctag = aliased(Tag)
    async with get_session() as session:
        rows = (await session.execute(
            select(
                PresentationReview.image_record_id,
                PresentationReview.tag_id,
                PresentationReview.conflict_tag_id,
                PresentationReview.conflict_score,
                PresentationReview.mode,
                ImageRecord.path, ImageRecord.thumbnail_path,
                ImageRecord.sha256, ImageRecord.mime,
                ptag.name.label("tag_name"),
                ctag.name.label("conflict_name"),
            )
            .join(ImageRecord, ImageRecord.id == PresentationReview.image_record_id)
            .join(ptag, ptag.id == PresentationReview.tag_id)
            .outerjoin(ctag, ctag.id == PresentationReview.conflict_tag_id)
            .where(PresentationReview.resolved_at.is_(None))
            .order_by(PresentationReview.conflict_score.desc())
        )).all()
    return jsonify({"items": [
        {
            "image_id": r.image_record_id,
            "tag_id": r.tag_id,
            "tag_name": r.tag_name,
            "conflict_tag_id": r.conflict_tag_id,
            "conflict_name": r.conflict_name,
            "conflict_score": r.conflict_score,
            "mode": r.mode,
            "thumbnail_url": thumbnail_url(r.thumbnail_path, r.sha256, r.mime),
            "image_url": image_url(r.path),
        }
        for r in rows
    ]})


@gallery_bp.route(
    "/hidden-review/<int:image_id>/<int:tag_id>/keep", methods=["POST"]
)
async def hidden_review_keep(image_id, tag_id):
    """Keep the auto-hide: resolve the flag; the tag stays applied."""
    async with get_session() as session:
        await session.execute(
            update(PresentationReview)
            .where(
                PresentationReview.image_record_id == image_id,
                PresentationReview.tag_id == tag_id,
            )
            .values(resolved_at=datetime.now(UTC))
        )
        await session.commit()
    return "", 204


@gallery_bp.route(
    "/hidden-review/<int:image_id>/<int:tag_id>/unhide", methods=["POST"]
)
async def hidden_review_unhide(image_id, tag_id):
    """Un-hide: remove the presentation tag (image returns to the gallery), record
    a rejection so the head LEARNS it misfired, and resolve the flag."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    async with get_session() as session:
        await session.execute(
            delete(image_tag).where(
                image_tag.c.image_record_id == image_id,
                image_tag.c.tag_id == tag_id,
            )
        )
        await session.execute(
            pg_insert(TagSuggestionRejection)
            .values(image_record_id=image_id, tag_id=tag_id)
            .on_conflict_do_nothing()
        )
        await session.execute(
            update(PresentationReview)
            .where(
                PresentationReview.image_record_id == image_id,
                PresentationReview.tag_id == tag_id,
            )
            .values(resolved_at=datetime.now(UTC))
        )
        await session.commit()
    return "", 204


# One keep-from-viewers call carries at most this many pictures: a gallery
# selection, not the whole library in one request.
_MAX_KEPT_PER_CALL = 5000


@gallery_bp.route("/kept-from-viewers", methods=["POST"])
async def set_kept_from_viewers():
    """`{image_ids, kept}`: keep these pictures from every account without
    `curate` (kept: true), or let their artist's, collections' and posts'
    releases decide again (false). Answers how many changed."""
    body = await request.get_json(silent=True) or {}
    ids, kept = body.get("image_ids"), body.get("kept")
    if (
        not isinstance(ids, list) or not ids or len(ids) > _MAX_KEPT_PER_CALL
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        return jsonify({
            "error": f"image_ids must be a list of 1–{_MAX_KEPT_PER_CALL} picture ids",
        }), 400
    if not isinstance(kept, bool):
        return jsonify({"error": "kept must be true or false"}), 400
    async with get_session() as session:
        result = await session.execute(
            update(ImageRecord)
            .where(ImageRecord.id.in_(ids), ImageRecord.kept_from_viewers.is_not(kept))
            .values(kept_from_viewers=kept)
        )
        await session.commit()
    return jsonify({"changed": result.rowcount, "kept": kept})


@gallery_bp.route("/image/<int:image_id>", methods=["GET"])
async def image_detail(image_id: int):
    async with get_session() as session:
        svc = GalleryService(session, visibility.viewer_id(g.account))
        payload = await svc.get_image_with_tags(image_id)
    if payload is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(payload)


# ---- share copies (services/share_copy.py) ---------------------------------

@dataclass(frozen=True)
class _ShareItem:
    path: str
    mime: str
    stem: str


async def _share_items(session, ids: list[int], viewer: int | None) -> list[_ShareItem]:
    """The pictures to share that `viewer` can see (services/visibility.py),
    in the order asked, each with its readable name.

    The page number is the picture's place among its post's pictures in the
    order the post shows them (by id), and appears only for a post with more
    than one. The title is the post's translated title when it has one."""
    rows = (await session.execute(visibility.scope(
        select(
            ImageRecord.id, ImageRecord.path, ImageRecord.mime,
            ImageRecord.artist_id, ImageRecord.primary_post_id,
        ).where(ImageRecord.id.in_(ids)), viewer)
    )).all()
    by_id = {r.id: r for r in rows}
    artist_ids = {r.artist_id for r in rows if r.artist_id is not None}
    post_ids = {r.primary_post_id for r in rows if r.primary_post_id is not None}

    artists = dict((await session.execute(
        select(Artist.id, Artist.name).where(Artist.id.in_(artist_ids))
    )).all()) if artist_ids else {}
    titles = {
        p.id: p.post_title_translated or p.post_title
        for p in (await session.execute(
            select(Post.id, Post.post_title, Post.post_title_translated)
            .where(Post.id.in_(post_ids))
        )).all()
    } if post_ids else {}
    members: dict[int, list[int]] = {}
    if post_ids:
        for image_id, post_id in (await session.execute(
            select(ImageRecord.id, ImageRecord.primary_post_id)
            .where(ImageRecord.primary_post_id.in_(post_ids))
            .order_by(ImageRecord.id)
        )).all():
            members.setdefault(post_id, []).append(image_id)

    items = []
    for image_id in ids:
        r = by_id.get(image_id)
        if r is None:
            continue
        siblings = members.get(r.primary_post_id, [])
        page = siblings.index(r.id) + 1 if len(siblings) > 1 else None
        stem = share_stem(
            artists.get(r.artist_id), titles.get(r.primary_post_id), page, r.id,
        )
        items.append(_ShareItem(r.path, r.mime or "", stem))
    return items


async def _share_max_bytes(session) -> int:
    return (await ImportSettings.load(session)).share_max_mb * BYTES_PER_MB


def _render_share(item: _ShareItem, max_bytes: int) -> tuple[str, bytes, str] | None:
    """(file name, bytes, mime) for one share copy, or None when the file is
    missing. Runs in a worker thread: it reads the file and re-encodes it."""
    try:
        data = Path(item.path).read_bytes()
    except OSError:
        return None
    copy = render_share_copy(data, max_bytes) if item.mime.startswith("image/") else None
    if copy is None:
        return item.stem + original_ext(item.path), data, item.mime or "application/octet-stream"
    return item.stem + copy.ext, copy.data, copy.mime


@gallery_bp.route("/image/<int:image_id>/share", methods=["GET"])
async def share_image(image_id: int):
    """Download a picture's share copy: a readable name, under the share size
    cap, metadata removed. A video is sent as it is, under the readable name."""
    async with get_session() as session:
        items = await _share_items(session, [image_id], visibility.viewer_id(g.account))
        max_bytes = await _share_max_bytes(session)
    if not items:
        return jsonify({"error": "not found"}), 404
    item = items[0]
    no_store = {"Cache-Control": "no-store"}
    if not item.mime.startswith("image/"):
        if not await asyncio.to_thread(Path(item.path).is_file):
            return jsonify({"error": "file missing"}), 404
        resp = await send_file(item.path, mimetype=item.mime or None)
        resp.headers["Content-Disposition"] = content_disposition(
            item.stem + original_ext(item.path)
        )
        resp.headers.update(no_store)
        return resp
    rendered = await asyncio.to_thread(_render_share, item, max_bytes)
    if rendered is None:
        return jsonify({"error": "file missing"}), 404
    name, data, mime = rendered
    return Response(data, mimetype=mime, headers={
        "Content-Disposition": content_disposition(name), **no_store,
    })


@gallery_bp.route("/share.zip", methods=["GET"])
async def share_zip():
    """Download share copies of several pictures as one zip.

    `ids` is a comma-separated list of image ids, at most 100, kept in the
    order given. A picture whose file is missing is left out. The zip is sent
    as it's built, one picture at a time."""
    raw = request.args.get("ids", "")
    try:
        ids = list(dict.fromkeys(int(x) for x in raw.split(",") if x.strip()))
    except ValueError:
        return jsonify({"error": "ids must be comma-separated image ids"}), 400
    if not ids:
        return jsonify({"error": "ids is required"}), 400
    if len(ids) > MAX_ZIP_IMAGES:
        return jsonify({"error": f"at most {MAX_ZIP_IMAGES} pictures per zip"}), 400
    async with get_session() as session:
        items = await _share_items(session, ids, visibility.viewer_id(g.account))
        max_bytes = await _share_max_bytes(session)
    if not items:
        return jsonify({"error": "not found"}), 404

    async def body():
        stream = ZipStream()
        taken: set[str] = set()
        with open_zip(stream) as zf:
            for item in items:
                rendered = await asyncio.to_thread(_render_share, item, max_bytes)
                if rendered is None:
                    continue
                name, data, _mime = rendered
                name = unique_name(name, taken)
                taken.add(name)
                zf.writestr(name, data)
                yield stream.drain()
        yield stream.drain()

    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    resp = Response(body(), mimetype="application/zip", headers={
        "Content-Disposition": content_disposition(
            f"Curator – {len(items)} pictures – {stamp}.zip"
        ),
        "Cache-Control": "no-store",
    })
    # Quart stops sending a response body after 60 s by default. A zip of 100
    # large pictures can take longer to render, and it is sent as it renders.
    resp.timeout = None
    return resp
