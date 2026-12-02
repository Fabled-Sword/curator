"""Posts: an editor writes one, chooses its pictures and cover, and releases
it to audiences from a date (services/release_posts.py).

  GET    /api/posts                  a page of posts: an editor's every post
                                     (?status=draft|scheduled|released), or the
                                     posts released to the reader; ?q= keeps
                                     those whose title contains it
  GET    /api/posts/<id>             one post, if the reader may read it
  POST   /api/posts                  {title, body?, image_ids?}: a new draft
  PATCH  /api/posts/<id>             {title?, body?, cover_image_id?}
  DELETE /api/posts/<id>             the pictures stay in the library
  PUT    /api/posts/<id>/images      {image_ids}: its pictures, in this order
  POST   /api/posts/<id>/images      {image_ids}: added at the end
  GET    /api/posts/<id>/releases    who it is released to, and from when
  PUT    /api/posts/<id>/releases    {releases}: replaces them (as for artists)
  POST   /api/posts/preview          {body}: the body as a reader will see it

Reading needs only an account; the rest needs `curate`. A post the reader
may not read is 404, the same as one that doesn't exist.
"""

from quart import Blueprint, g, jsonify, request

from ..extensions import get_session
from ..models import ItemRelease, ReleasePost
from ..models.release_post import MAX_POST_IMAGES
from ..services import release_posts, releases, visibility
from ..services.post_writing import render_body

release_posts_bp = Blueprint("release_posts", __name__, url_prefix="/api/posts")

_PAGE = 30


def _bad(exc: Exception):
    return jsonify({"error": str(exc)}), 400


def _missing():
    return jsonify({"error": "not_found"}), 404


async def _one(session, post: ReleasePost, viewer=None) -> dict:
    return (await release_posts.posts_json(session, [post], viewer, full=True))[0]


@release_posts_bp.route("", methods=["GET"])
async def list_posts():
    status = request.args.get("status") or None
    if status is not None and status not in release_posts.STATUSES:
        return jsonify({"error": f"status is one of {', '.join(release_posts.STATUSES)}"}), 400
    try:
        offset = max(0, int(request.args.get("offset", "0")))
    except ValueError:
        return jsonify({"error": "offset must be a number"}), 400
    viewer = visibility.viewer_id(g.account)
    async with get_session() as session:
        rows, more = await release_posts.list_posts(
            session, viewer, status=status, offset=offset, limit=_PAGE,
            title=(request.args.get("q") or "").strip()[:200],
        )
        body = await release_posts.posts_json(session, rows, viewer, full=False)
    return jsonify({"posts": body, "next_offset": offset + len(rows) if more else None})


@release_posts_bp.route("/<int:post_id>", methods=["GET"])
async def get_post(post_id: int):
    viewer = visibility.viewer_id(g.account)
    async with get_session() as session:
        post = await release_posts.readable(session, post_id, viewer)
        if post is None:
            return _missing()
        return jsonify(await _one(session, post, viewer))


@release_posts_bp.route("", methods=["POST"])
async def create_post():
    body = await request.get_json(silent=True) or {}
    try:
        title = release_posts.clean_title(body.get("title"))
        text = release_posts.clean_body(body.get("body"))
        ids = release_posts.image_ids_of(body.get("image_ids", []), allow_empty=True)
    except ValueError as exc:
        return _bad(exc)
    async with get_session() as session:
        post = ReleasePost(user_id=g.account.id, title=title, body=text)
        session.add(post)
        await session.flush()
        await release_posts.set_images(session, post, await release_posts.existing(session, ids))
        await session.commit()
        await session.refresh(post)
        return jsonify(await _one(session, post)), 201


@release_posts_bp.route("/<int:post_id>", methods=["PATCH"])
async def update_post(post_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        post = await session.get(ReleasePost, post_id)
        if post is None:
            return _missing()
        try:
            if "title" in body:
                post.title = release_posts.clean_title(body["title"])
            if "body" in body:
                post.body = release_posts.clean_body(body["body"])
        except ValueError as exc:
            return _bad(exc)
        if "cover_image_id" in body:
            cover = body["cover_image_id"]
            if cover is not None and cover not in await release_posts.image_ids(session, post_id):
                return jsonify({"error": "the cover is one of the post's pictures"}), 400
            post.cover_image_id = cover
        await session.commit()
        await session.refresh(post)
        return jsonify(await _one(session, post))


@release_posts_bp.route("/<int:post_id>", methods=["DELETE"])
async def delete_post(post_id: int):
    async with get_session() as session:
        post = await session.get(ReleasePost, post_id)
        if post is None:
            return _missing()
        await session.delete(post)
        await session.commit()
    return "", 204


async def _set_images(post_id: int, *, append: bool):
    body = await request.get_json(silent=True) or {}
    try:
        ids = release_posts.image_ids_of(body.get("image_ids"), allow_empty=not append)
    except ValueError as exc:
        return _bad(exc)
    async with get_session() as session:
        post = await session.get(ReleasePost, post_id)
        if post is None:
            return _missing()
        found = await release_posts.existing(session, ids)
        current = await release_posts.image_ids(session, post_id) if append else []
        wanted = list(dict.fromkeys(current + found))
        if len(wanted) > MAX_POST_IMAGES:
            return jsonify({"error": f"a post holds at most {MAX_POST_IMAGES} pictures"}), 400
        await release_posts.set_images(session, post, wanted)
        await session.commit()
        await session.refresh(post)
        answer = await _one(session, post)
    return jsonify({
        **answer, "added": len(wanted) - len(current), "unknown": len(ids) - len(found),
    })


@release_posts_bp.route("/<int:post_id>/images", methods=["PUT"])
async def set_post_images(post_id: int):
    return await _set_images(post_id, append=False)


@release_posts_bp.route("/<int:post_id>/images", methods=["POST"])
async def add_post_images(post_id: int):
    return await _set_images(post_id, append=True)


@release_posts_bp.route("/<int:post_id>/releases", methods=["GET"])
async def get_post_releases(post_id: int):
    async with get_session() as session:
        if await session.get(ReleasePost, post_id) is None:
            return _missing()
        shared = await releases.releases_json(session, ItemRelease.release_post_id, [post_id])
    return jsonify({"releases": shared[post_id]})


@release_posts_bp.route("/<int:post_id>/releases", methods=["PUT"])
async def put_post_releases(post_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        post = await session.get(ReleasePost, post_id)
        if post is None:
            return _missing()
        try:
            wanted = await releases.parse_releases(session, body.get("releases", []), curates=True)
        except ValueError as exc:
            return _bad(exc)
        await releases.replace_releases(
            session, ItemRelease.release_post_id, post_id, wanted, by=g.account.id,
        )
        await session.commit()
        await session.refresh(post)
        return jsonify(await _one(session, post))


@release_posts_bp.route("/preview", methods=["POST"])
async def preview_post():
    body = await request.get_json(silent=True) or {}
    try:
        text = release_posts.clean_body(body.get("body"))
    except ValueError as exc:
        return _bad(exc)
    return jsonify({"html": render_body(text)})
