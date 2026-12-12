"""Cursor-paginated gallery queries.

Cursor format: opaque base64-encoded "<iso8601_effective_date>:<image_id>".

Pagination key is (effective_date DESC, id DESC) where effective_date is
COALESCE(post.post_date, image_record.created_at) so the gallery surfaces
images by ORIGINAL publish date when known, falling back to FC's scan
date. Important for migrated content: tens of thousands of images scanned in a
single week would otherwise all share the same created_at and pile up in one
month bucket. The effective_date spreads them across the years they
were originally published.

Decoding rejects malformed cursors with a ValueError; the API layer
translates that to HTTP 400.
"""

import math
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import Select, and_, distinct, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer

from ..locations import CONTENT_ROOT, CONTENT_URL, THUMBS_DIR, THUMBS_URL
from ..models import (
    Artist,
    ArtistVisit,
    ImageProvenance,
    ImageRecord,
    ImageVariant,
    PictureText,
    Post,
    Source,
    Tag,
    TagPositiveConfirmation,
    collection_image,
)
from ..models.tag import CHROME_SYSTEM_TAGS, PROCESS_SYSTEM_TAGS, image_tag
from . import visibility
from .pagination import decode_cursor, encode_cursor
from .tag_query import (
    fandom_join_alias,
    image_in_any_tag_scope,
    image_in_tag_scope,
    serialize_tag,
    tag_columns,
)

# Reserved `platform` filter value selecting images with NO platformed
# provenance (filesystem imports). Returned by facets() as a null-valued
# bucket; the frontend maps that null back to this sentinel in the URL so the
# bucket is selectable. Underscore-wrapped so it can't collide with a real
# gallery-dl platform name (patreon/hentaifoundry/...).
UNSOURCED_PLATFORM = "__unsourced__"


# A listing never reads the 1152-float embedding, yet it is most of an
# image_record row's weight: 60 rows load in about 2 ms without it and 27 ms
# with it. Queries that build pages from ImageRecord rows pass this; the few
# readers of the vector (similar, scoring) select it themselves.
WITHOUT_EMBEDDING = defer(ImageRecord.siglip_embedding)


def _effective_date_col():
    """The materialized gallery sort key: image_record.effective_date
    (alembic 0035) = COALESCE(primary post's post_date, created_at),
    maintained at write time by the importer.

    Canonical sort/group/filter key across the gallery so images attached
    to a post surface at their original publish date, not their FC import
    date — and, now that it's a single indexed column rather than a
    COALESCE across the Post outer join, the cursor scroll is an index
    range scan instead of a full re-sort per page.
    """
    return ImageRecord.effective_date


# Sort key -> the materialized column the gallery orders + cursors on. Both are
# indexed (DESC, id DESC), so every sort is a forward index range scan.
#   newest/oldest    → effective_date    (primary post's date, else download)
#   posted_new/_old  → earliest_post_date (earliest publish across ALL posts)
_SORT_COLUMNS = {
    "newest": ImageRecord.effective_date,
    "oldest": ImageRecord.effective_date,
    "posted_new": ImageRecord.earliest_post_date,
    "posted_old": ImageRecord.earliest_post_date,
}
_ASCENDING_SORTS = {"oldest", "posted_old"}


def _sort_column(sort: str):
    """The materialized date column a gallery sort orders/cursors on (falls back
    to effective_date for any unknown sort)."""
    return _SORT_COLUMNS.get(sort, ImageRecord.effective_date)


def _outer_join_primary_post(stmt: Select) -> Select:
    """LEFT JOIN Post on ImageRecord.primary_post_id so the COALESCE
    above sees Post.post_date when available. Images without a post
    survive the join as NULL on the Post side; COALESCE handles it."""
    return stmt.outerjoin(Post, Post.id == ImageRecord.primary_post_id)


@dataclass(frozen=True)
class GalleryImage:
    id: int
    path: str
    sha256: str
    mime: str
    width: int | None
    height: int | None
    created_at: datetime          # FC's row-insert time
    effective_date: datetime      # COALESCE(post.post_date, created_at)
    posted_at: datetime | None    # post.post_date if known, else None
    thumbnail_url: str
    artist: dict | None = None
    post_id: int | None = None
    # In a stacked page: the pictures of this post the tile stands for, this
    # one first. Unstacked, just this picture.
    stack_ids: tuple[int, ...] = ()
    # Copies of this tile's pictures that the artist posted again in other
    # posts; they are in stack_ids too.
    variant_ids: tuple[int, ...] = ()
    # Arrived since the operator last opened this picture's artist.
    is_new: bool = False


@dataclass(frozen=True)
class GalleryPage:
    images: list[GalleryImage]
    next_cursor: str | None
    date_groups: list[tuple[int, int, list[int]]]  # (year, month, [image_id...])


@dataclass(frozen=True)
class TimelineBucket:
    year: int
    month: int
    count: int


@dataclass(frozen=True)
class GalleryFacets:
    total: int                       # images matching the FULL active filter
    platforms: list[dict]            # [{"value": str|None, "count": int}], null = unsourced
    untagged: int                    # how many the Untagged flag would isolate
    no_artist: int                   # how many the No-artist flag would isolate
    date_min: datetime | None
    date_max: datetime | None


# Related tags: the tags that turn up in a filter's results much more often
# than in the library as a whole. Counting runs over at most the newest
# RELATED_SAMPLE matches, so a filter matching most of the library still
# answers quickly; RELATED_CANDIDATES of the commonest tags there are then
# ranked against their library-wide frequency.
RELATED_TAG_LIMIT = 20
RELATED_SAMPLE = 20_000
RELATED_CANDIDATES = 200


@dataclass(frozen=True)
class RelatedTag:
    id: int
    name: str
    kind: str
    count: int                       # pictures in the (sampled) results carrying it


@dataclass(frozen=True)
class RelatedTags:
    tags: list[RelatedTag]
    counted: int                     # results the counts were taken over
    sampled: bool                    # True when the results ran past RELATED_SAMPLE


def rank_related(
    counts: dict[int, int], library: dict[int, int], counted: int, library_total: int,
) -> list[tuple[int, float]]:
    """Order candidate tags by how much more common they are in the results
    than in the library, weighted by how many results carry them:
    count × ln(share in results / share in library). A tag no more common in
    the results than everywhere else scores nothing and is left out, so tags on
    half the library (`wip`, the commonest general tags) don't crowd the list,
    and a tag seen once doesn't outrank one seen hundreds of times."""
    ranked = []
    for tag_id, count in counts.items():
        lib = library.get(tag_id, 0)
        if count < 2 or lib <= 0 or counted <= 0 or library_total <= 0:
            continue
        lift = (count / counted) / (lib / library_total)
        if lift <= 1.0:
            continue
        ranked.append((tag_id, count * math.log(lift)))
    ranked.sort(key=lambda pair: (-pair[1], pair[0]))
    return ranked


def thumbnail_url(thumbnail_path: str | None, sha256_hex: str, mime: str) -> str:
    """Return the URL to fetch a thumbnail.

    The stored thumbnail_path is the file in the thumbnails folder; its URL
    is the same path under /thumbs. With no thumbnail recorded yet, the URL
    is derived from (sha256, mime) and 404s until the thumbnailer catches up.
    The stored path is preferred because the thumbnailer picks .png or .jpg
    from transparency, which the MIME type does not predict.
    """
    rel = thumbnail_relpath(thumbnail_path, sha256_hex, mime)
    return f"{THUMBS_URL}/{quote(rel, safe='/')}"


def thumbnail_relpath(thumbnail_path: str | None, sha256_hex: str, mime: str) -> str:
    """The thumbnail's file inside the thumbnails folder (see thumbnail_url)."""
    if thumbnail_path:
        return _relative_to(THUMBS_DIR, thumbnail_path)
    ext = ".png" if mime in ("image/png", "image/gif") else ".jpg"
    return f"{sha256_hex[:3]}/{sha256_hex}{ext}"


def image_url(path: str) -> str:
    """Return the URL to fetch the full-size original from the library.

    The on-disk `path` mirrors the source tree (artist/post folders), so it can
    contain characters that are special in a URL: '#' (post titles like
    'BLUE#59'), spaces, '?', '%'. An unencoded '#' is read by the browser as a
    fragment and never reaches the server, so the path is percent-encoded,
    keeping '/' as the segment separator."""
    return f"{CONTENT_URL}/{quote(content_relpath(path), safe='/')}"


def content_relpath(path: str) -> str:
    """The original's file inside the library folder (see image_url)."""
    return _relative_to(CONTENT_ROOT, path)


def _relative_to(root: Path, path: str) -> str:
    return path.removeprefix(f"{root}/").lstrip("/")


def _require_single_filter(
    tag_ids, post_id, artist_id, tag_or_groups=None, tag_exclude=None,
) -> None:
    """post_id is the post-detail view — it can't combine with the
    composable filters. tag_ids / tag_or_groups / tag_exclude + artist_id
    (+ media_type) compose freely (AND)."""
    if post_id is not None and (
        tag_ids or artist_id is not None or tag_or_groups or tag_exclude
    ):
        raise ValueError(
            "post_id cannot be combined with tag or artist filters"
        )


def _apply_scope(
    stmt, *, tag_ids, post_id, artist_id, media_type,
    tag_or_groups=None, tag_exclude=None,
    platform=None, untagged=False, no_artist=False,
    date_from=None, date_to=None, hidden_tag_ids=None, collection_id=None,
    words=None,
    viewer=None,
):
    """Apply the composable gallery filters to a statement.

    All clauses are correlated EXISTS / scalar predicates on ImageRecord, so
    they AND together without row-multiplication and don't require any join to
    be present on `stmt` (the artist/platform paths alias Post/Source inside
    their own EXISTS).

    Tag filtering is one structured model: AND-of-OR plus exclusions.
    - tag_ids: image must carry ALL of them — one correlated EXISTS per tag
      (the AND-of-singletons "include" common case; light editor + back-compat).
    - tag_or_groups: list of OR-groups; the image must carry AT LEAST ONE tag
      from EACH group — one EXISTS(tag_id IN group) per group, AND'd across
      groups. (advanced editor)
    - tag_exclude: image must carry NONE of these — a single NOT EXISTS(tag_id
      IN exclude). (light "exclude" chips + advanced NOT)
    - post_id / artist_id: provenance EXISTS (post_id is exclusive, guarded
      by _require_single_filter).
    - media_type: 'image' | 'video' narrows by mime prefix.
    - platform: EXISTS a provenance→source with that platform; the
      UNSOURCED_PLATFORM sentinel inverts it (NO platformed provenance).
    - untagged: NOT EXISTS any image_tag row.
    - no_artist: ImageRecord.artist_id IS NULL.
    - date_from / date_to: half-open [from, to) bounds on effective_date.
    - words: the text read in the picture (picture_text, any reader) must
      contain every whitespace-separated word, case-insensitively, as a
      substring, so a word in a script written without spaces matches too.
    - collection_id: EXISTS a collection_image row putting the image in that
      collection.
    - viewer: the account id whose view this is (services/visibility.py), or
      None for an account that sees the whole library.
    """
    # Every tag clause goes through image_in_tag_scope/_any: a fandom tag also
    # matches images carrying any of its characters (Tag.fandom_id). Include,
    # OR-group, and exclude are all symmetric on that membership.
    for tid in tag_ids or []:
        stmt = stmt.where(image_in_tag_scope(tid))
    for group in tag_or_groups or []:
        if not group:
            continue  # an empty OR-group would match nothing; treat as absent
        stmt = stmt.where(image_in_any_tag_scope(group))
    if tag_exclude:
        stmt = stmt.where(~image_in_any_tag_scope(tag_exclude))
    # Presentation chrome (banner / editor screenshot) is hidden from the default
    # gallery — an implicit exclude the caller supplies unless the operator asked
    # to include hidden or is explicitly filtering for a presentation tag.
    # `wip` is NOT hidden. Resolved to ids by _hidden_tag_ids.
    if hidden_tag_ids:
        stmt = stmt.where(~image_in_any_tag_scope(hidden_tag_ids))
    prov = _provenance_clause(post_id, artist_id)
    if prov is not None:
        stmt = stmt.where(prov)
    if media_type == "image":
        stmt = stmt.where(ImageRecord.mime.like("image/%"))
    elif media_type == "video":
        stmt = stmt.where(ImageRecord.mime.like("video/%"))
    if platform is not None:
        stmt = stmt.where(_platform_clause(platform))
    if untagged:
        stmt = stmt.where(
            ~exists().where(image_tag.c.image_record_id == ImageRecord.id)
        )
    if no_artist:
        stmt = stmt.where(ImageRecord.artist_id.is_(None))
    for word in _words(words):
        stmt = stmt.where(exists().where(
            PictureText.image_record_id == ImageRecord.id,
            PictureText.text.ilike(f"%{_like_escape(word)}%", escape="\\"),
        ))
    if collection_id is not None:
        stmt = stmt.where(exists().where(
            collection_image.c.image_record_id == ImageRecord.id,
            collection_image.c.collection_id == collection_id,
        ))
        if viewer is not None:
            stmt = stmt.where(visibility.collection_open_to(collection_id, viewer))
    eff = _effective_date_col()
    if date_from is not None:
        stmt = stmt.where(eff >= date_from)
    if date_to is not None:
        stmt = stmt.where(eff < date_to)
    return visibility.scope(stmt, viewer)


# A words search takes at most this many words; more add nothing a person
# typing a phrase from a page needs, and each is its own clause.
MAX_WORDS = 8


def _words(words: str | None) -> list[str]:
    """The distinct words of a words search, in order, at most MAX_WORDS."""
    out: list[str] = []
    for w in (words or "").split():
        if w.lower() not in (o.lower() for o in out):
            out.append(w)
    return out[:MAX_WORDS]


def _like_escape(text: str) -> str:
    """`text` with LIKE's wildcards escaped, to match literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _platform_clause(platform):
    """Correlated EXISTS on a provenance row whose Source carries `platform`.
    The UNSOURCED_PLATFORM sentinel inverts to NOT EXISTS(any sourced
    provenance) — i.e. filesystem-imported content with no platform."""
    src = aliased(Source)
    if platform == UNSOURCED_PLATFORM:
        return ~exists().where(
            ImageProvenance.image_record_id == ImageRecord.id,
            ImageProvenance.source_id == src.id,
        )
    return exists().where(
        ImageProvenance.image_record_id == ImageRecord.id,
        ImageProvenance.source_id == src.id,
        src.platform == platform,
    )


def _provenance_clause(post_id, artist_id):
    """Correlated EXISTS clause (NOT a join) so an image with multiple
    matching provenance rows is returned exactly once and the
    (effective_date DESC, id DESC) cursor ordering is unaffected."""
    if post_id is not None:
        return exists().where(
            ImageProvenance.image_record_id == ImageRecord.id,
            ImageProvenance.post_id == post_id,
        )
    if artist_id is not None:
        # Use Post.artist_id (alembic 0030 denormalized column) instead
        # of joining through ImageProvenance.source_id → Source.artist_id.
        # The denormalization is the always-present linkage; the source
        # path now drops NULL-source provenance rows (filesystem-imported
        # content) which would otherwise vanish from artist-filtered
        # gallery views.
        # ALIAS Post: the gallery query outer-joins Post on
        # ImageRecord.primary_post_id (`_outer_join_primary_post`).
        # SQLAlchemy would otherwise correlate a bare `Post` reference
        # in this EXISTS subquery to that outer Post (which is NULL for
        # images with no primary post), and the filter would silently
        # match nothing.
        post_inner = aliased(Post)
        return exists().where(
            ImageProvenance.image_record_id == ImageRecord.id,
            ImageProvenance.post_id == post_inner.id,
            post_inner.artist_id == artist_id,
        )
    return None


def _gallery_images(rows, artists: dict[int, dict],
                    new_ids: frozenset[int] = frozenset()) -> list[GalleryImage]:
    """Build GalleryImage list from (record, posted_at, eff_date) rows + the
    artist hydration map. Shared by scroll() and similar()."""
    return [
        GalleryImage(
            id=record.id,
            path=record.path,
            sha256=record.sha256,
            mime=record.mime,
            width=record.width,
            height=record.height,
            created_at=record.created_at,
            effective_date=eff_date,
            posted_at=posted_at,
            thumbnail_url=thumbnail_url(record.thumbnail_path, record.sha256, record.mime),
            artist=artists.get(record.id),
            post_id=record.primary_post_id,
            stack_ids=(record.id,),
            is_new=record.id in new_ids,
        )
        for record, posted_at, eff_date in rows
    ]


# How many rows a stacked page reads ahead per tile it returns. A post of
# more pictures than the read-ahead still comes back as one tile; the rest of
# it opens a second tile on the next page.
_STACK_READ_AHEAD = 8
_STACK_READ_MAX = 2000


def _stack_runs(rows, limit: int, full: bool):
    """Split (id, post_id, eff) rows, in gallery order, into runs of one
    post's pictures, each run a tile. A picture with no post is a tile of
    its own. Returns the first `limit` runs and whether more follow.

    A post's pictures share its date, so in gallery order they sit next to
    each other. When the read stopped short of the library (`full`), the
    last run may be cut off, so it is left for the next page."""
    runs: list[list] = []
    for row in rows:
        key = row[1] if row[1] is not None else ("image", row[0])
        if runs and runs[-1][0] == key:
            runs[-1][1].append(row)
        else:
            runs.append([key, [row]])
    more = len(runs) > limit
    if more:
        runs = runs[:limit]
    elif full and len(runs) > 1:
        runs = runs[:-1]
        more = True
    elif full:
        more = True
    return [r[1] for r in runs], more


def _diversify_similar(src, rows, limit, *, dup_threshold=32, lam=0.40):
    """Trim a nearest-cosine candidate pool down to `limit` diverse picks.

    1. pHash collapse: drop any candidate whose perceptual hash is within
       `dup_threshold` Hamming bits of the anchor or an already-kept candidate —
       so a reposted banner (and the anchor's own clones) appears at most once.
    2. MMR (Maximal Marginal Relevance): greedily pick the candidate maximising
       `lam * sim_to_anchor - (1 - lam) * max_sim_to_already_picked`. This keeps
       the most relevant up top but pushes the selection to SPAN clusters
       instead of returning 40 variations of one image.

    `lam` is the variance dial: lower = weight the diversity penalty harder, so
    the rail reaches further across clusters (operator wanted MORE variance,
    2026-07-01 — dropped 0.55→0.40, dup 6→8, paired with a wider pool in
    `similar()`).

    `dup_threshold` counts Hamming bits, so it moved 8→32 when the pHash went
    from 64 to 256 bits (migration 0098) — the same fraction of the
    hash, i.e. the same tuning, unchanged. This collapse is
    DISPLAY-only: it hides a near-dup from one rail, it never drops a record.

    Falls back to nearest-order (`rows[:limit]`) on any failure or a small pool.
    """
    if len(rows) <= 1:
        return rows[:limit]
    try:
        import imagehash
        import numpy as np
    except Exception:
        return rows[:limit]

    # --- 1. pHash near-duplicate collapse (videos/NULL phash pass through) ---
    kept = []
    seen = []
    if src.phash:
        try:
            seen.append(imagehash.hex_to_hash(src.phash))
        except Exception:
            pass
    for row in rows:
        ph = row[0].phash
        if ph:
            try:
                h = imagehash.hex_to_hash(ph)
                if any((h - k) <= dup_threshold for k in seen):
                    continue
                seen.append(h)
            except Exception:
                pass
        kept.append(row)
    if len(kept) <= limit:
        return kept

    # --- 2. MMR re-rank on the L2-normalised SigLIP embeddings ---
    try:
        a = np.asarray(src.siglip_embedding, dtype=np.float32)
        a = a / (np.linalg.norm(a) or 1.0)
        V = np.vstack([
            np.asarray(row[0].siglip_embedding, dtype=np.float32) for row in kept
        ])
        V = V / np.clip(np.linalg.norm(V, axis=1, keepdims=True), 1e-8, None)
    except Exception:
        return kept[:limit]

    rel = V @ a                                  # (N,) cosine to the anchor
    n = len(kept)
    picked_mask = np.zeros(n, dtype=bool)
    max_sim = np.zeros(n, dtype=np.float32)      # max sim to anything picked yet
    order = []
    for _ in range(min(limit, n)):
        scores = lam * rel - (1.0 - lam) * max_sim
        scores[picked_mask] = -np.inf
        i = int(np.argmax(scores))
        order.append(i)
        picked_mask[i] = True
        max_sim = np.maximum(max_sim, V @ V[i])
    return [kept[i] for i in order]


def _reach_sample(rows, limit, reach):
    """From a distance-sorted candidate pool (nearest first), pick a spread of ranks
    that MIXES near (tag the current cluster) and mid-far (escape it) BEFORE dedup +
    MMR — the Explore "reach" dial.

    reach in (0, 1]: the sampled span grows outward from the anchor (0.25→1.0 of the
    pool), evenly strided from rank 0 so the nearest are still represented. In a
    dense signature the nearest ranks are near-identical, so reaching farther is the
    only way to hand MMR genuinely different content — MMR alone can't escape a pool
    that's already all-near. reach<=0 or a small pool passes through unchanged."""
    n = len(rows)
    want = max(limit * 8, 100)
    if reach <= 0 or n <= want:
        return rows
    span = int(min(1.0, 0.25 + 0.75 * reach) * n)
    idx = sorted({min(int(i * span / want), n - 1) for i in range(want)})
    return [rows[i] for i in idx]


async def _artists_for(session, image_ids: list[int]) -> dict[int, dict]:
    """Map image_id -> {"name","slug"} via the canonical
    image_record.artist_id. Bounded by page size."""
    if not image_ids:
        return {}
    stmt = (
        select(ImageRecord.id, Artist.name, Artist.slug)
        .join(Artist, Artist.id == ImageRecord.artist_id)
        .where(ImageRecord.id.in_(image_ids))
    )
    return {
        img_id: {"name": name, "slug": slug}
        for img_id, name, slug in (await session.execute(stmt)).all()
    }


async def _new_ids(session, image_ids: list[int]) -> frozenset[int]:
    """The pictures among `image_ids` that arrived after their artist was
    last opened: what the artist's "N new" badge counts."""
    if not image_ids:
        return frozenset()
    rows = (
        await session.execute(
            select(ImageRecord.id)
            .join(ArtistVisit, ArtistVisit.artist_id == ImageRecord.artist_id)
            .where(and_(
                ImageRecord.id.in_(image_ids),
                ImageRecord.created_at > ArtistVisit.last_viewed_at,
            ))
        )
    ).scalars().all()
    return frozenset(rows)


class GalleryService:
    """The gallery's reads. `viewer` is whose view it is: the account id from
    visibility.viewer_id, or None (the default) for the whole library, as an
    editor or admin sees it. Every route passes it; every scope in here
    applies it (_apply_scope), and the picture detail and its neighbours
    honour it too."""

    def __init__(self, session: AsyncSession, viewer: int | None = None):
        self.session = session
        self.viewer = viewer

    def _apply_scope(self, stmt, **filters):
        return _apply_scope(stmt, viewer=self.viewer, **filters)

    async def _hidden_tag_ids(
        self, include_hidden, tag_ids, tag_or_groups,
    ) -> list[int] | None:
        """Chrome (banner) tag ids to implicitly exclude from a gallery query, or
        None. None when the caller asked to include hidden, when the operator is
        explicitly filtering FOR a chrome tag (they clearly want to see it), or when
        no chrome tags exist. (Editor screenshot is a PROCESS tag
        — shown — so only `banner` hides here.)"""
        if include_hidden:
            return None
        rows = await self.session.execute(
            select(Tag.id).where(
                Tag.is_system.is_(True),
                Tag.name.in_(CHROME_SYSTEM_TAGS),
            )
        )
        pres = [r[0] for r in rows]
        if not pres:
            return None
        explicit = set(tag_ids or [])
        for group in tag_or_groups or []:
            explicit.update(group)
        if explicit & set(pres):
            return None
        return pres

    async def scroll(
        self,
        cursor: str | None,
        limit: int = 50,
        tag_ids: list[int] | None = None,
        post_id: int | None = None,
        artist_id: int | None = None,
        media_type: str | None = None,
        sort: str = "newest",
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False,
        no_artist: bool = False,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> GalleryPage:
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )

        # eff is the ACTIVE sort column (effective_date or earliest_post_date);
        # the cursor, ordering and year/month grouping all key off it, so the
        # 'post date' sort paginates + buckets by original publish transparently.
        eff = _sort_column(sort)
        stmt = select(ImageRecord, Post.post_date, eff.label("eff")).options(
            WITHOUT_EMBEDDING
        )
        stmt = _outer_join_primary_post(stmt)
        stmt = self._apply_scope(
            stmt, tag_ids=tag_ids, post_id=post_id,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, hidden_tag_ids=hidden,
            collection_id=collection_id, words=words,
        )

        descending = sort not in _ASCENDING_SORTS
        if cursor:
            cur_ts, cur_id = decode_cursor(cursor)
            # The cursor is just (last eff, last id); the request's sort
            # decides which side of it the next page lies on.
            if descending:
                stmt = stmt.where(
                    or_(eff < cur_ts, and_(eff == cur_ts, ImageRecord.id < cur_id))
                )
            else:
                stmt = stmt.where(
                    or_(eff > cur_ts, and_(eff == cur_ts, ImageRecord.id > cur_id))
                )

        if descending:
            stmt = stmt.order_by(eff.desc(), ImageRecord.id.desc())
        else:
            stmt = stmt.order_by(eff.asc(), ImageRecord.id.asc())
        stmt = stmt.limit(limit + 1)
        rows = (await self.session.execute(stmt)).all()

        next_cursor = None
        if len(rows) > limit:
            last_record, _last_posted_at, last_eff = rows[limit - 1]
            next_cursor = encode_cursor(last_eff, last_record.id)
            rows = rows[:limit]

        ids = [r[0].id for r in rows]
        artists = await _artists_for(self.session, ids)
        images = _gallery_images(rows, artists, await _new_ids(self.session, ids))
        return GalleryPage(
            images=images,
            next_cursor=next_cursor,
            date_groups=_group_by_year_month(images),
        )

    async def scroll_stacks(
        self,
        cursor: str | None,
        limit: int = 50,
        sort: str = "newest",
        **filters,
    ) -> GalleryPage:
        """Like `scroll`, with each post's pictures folded into one tile: the
        tile is the post's first picture in gallery order and carries the ids
        of the post's pictures that match the filter. `limit` counts tiles.

        A picture the artist posted again in another post (an `ImageVariant`
        copy) folds under the copy that leads it (the one in the preferred
        language, else the earliest; see services/variant_fold): it leaves its
        own post's tile and joins the lead's tile, listed in `variant_ids`. A
        copy whose lead doesn't match the filter keeps its place."""
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        if filters.get("post_id") is not None:
            return await self.scroll(cursor=cursor, limit=limit, sort=sort, **filters)
        filters = {"tag_ids": None, "post_id": None, "artist_id": None,
                   "media_type": None, **filters}
        _require_single_filter(
            filters.get("tag_ids"), None, filters.get("artist_id"),
            filters.get("tag_or_groups"), filters.get("tag_exclude"),
        )
        include_hidden = filters.pop("include_hidden", False)
        hidden = await self._hidden_tag_ids(
            include_hidden, filters.get("tag_ids"), filters.get("tag_or_groups"),
        )
        eff = _sort_column(sort)
        stmt = select(ImageRecord.id, ImageRecord.primary_post_id, eff.label("eff"))
        stmt = _outer_join_primary_post(stmt)
        stmt = self._apply_scope(stmt, hidden_tag_ids=hidden, **filters)
        descending = sort not in _ASCENDING_SORTS
        if cursor:
            cur_ts, cur_id = decode_cursor(cursor)
            if descending:
                stmt = stmt.where(
                    or_(eff < cur_ts, and_(eff == cur_ts, ImageRecord.id < cur_id))
                )
            else:
                stmt = stmt.where(
                    or_(eff > cur_ts, and_(eff == cur_ts, ImageRecord.id > cur_id))
                )
        if descending:
            stmt = stmt.order_by(eff.desc(), ImageRecord.id.desc())
        else:
            stmt = stmt.order_by(eff.asc(), ImageRecord.id.asc())
        read = min(_STACK_READ_MAX, (limit + 1) * _STACK_READ_AHEAD)
        rows = (await self.session.execute(stmt.limit(read))).all()
        full = len(rows) == read
        scope = {**filters, "hidden_tag_ids": hidden}
        lead_of = dict((await self.session.execute(
            select(ImageVariant.image_id, ImageVariant.lead_id)
            .where(ImageVariant.image_id.in_([r[0] for r in rows]))
        )).all()) if rows else {}
        if lead_of:
            shown = await self._in_scope(set(lead_of.values()), scope)
            rows = [r for r in rows if lead_of.get(r[0]) not in shown]
        runs, more = _stack_runs(rows, limit, full=full)

        next_cursor = None
        if more and runs:
            last = runs[-1][-1]
            next_cursor = encode_cursor(last[2], last[0])
        cover_ids = [run[0][0] for run in runs]
        if not cover_ids:
            return GalleryPage(images=[], next_cursor=None, date_groups=[])
        copies = await self._copies_of(runs, scope)
        members = {
            run[0][0]: tuple(r[0] for r in run)
            + tuple(i for r in run for i, _ in copies.get(r[0], ()))
            for run in runs
        }
        variants = {
            run[0][0]: tuple(
                i for r in run for i, post in copies.get(r[0], ()) if post != run[0][1]
            )
            for run in runs
        }
        full_rows = (
            await self.session.execute(
                _outer_join_primary_post(
                    select(ImageRecord, Post.post_date, eff.label("eff"))
                    .options(WITHOUT_EMBEDDING)
                ).where(ImageRecord.id.in_(cover_ids))
            )
        ).all()
        by_id = {r[0].id: r for r in full_rows}
        ordered = [by_id[i] for i in cover_ids if i in by_id]
        artists = await _artists_for(self.session, cover_ids)
        all_ids = [i for run in members.values() for i in run]
        new = await _new_ids(self.session, all_ids)
        images = [
            # A stack is new when any of its pictures is.
            replace(img, stack_ids=members[img.id], variant_ids=variants[img.id],
                    is_new=any(i in new for i in members[img.id]))
            for img in _gallery_images(ordered, artists)
        ]
        return GalleryPage(
            images=images,
            next_cursor=next_cursor,
            date_groups=_group_by_year_month(images),
        )

    async def _in_scope(self, ids: set[int], scope: dict) -> set[int]:
        """The pictures among `ids` that the current gallery filter shows."""
        if not ids:
            return set()
        stmt = self._apply_scope(select(ImageRecord.id).where(ImageRecord.id.in_(ids)), **scope)
        return set((await self.session.execute(stmt)).scalars().all())

    async def _copies_of(self, runs, scope: dict) -> dict[int, list[tuple[int, int | None]]]:
        """For each picture on the page, its later copies that the filter shows,
        as (id, post id), oldest first."""
        page_ids = {r[0] for run in runs for r in run}
        rows = (await self.session.execute(
            select(ImageVariant.lead_id, ImageRecord.id, ImageRecord.primary_post_id)
            .join(ImageRecord, ImageRecord.id == ImageVariant.image_id)
            .where(ImageVariant.lead_id.in_(page_ids))
            .order_by(ImageRecord.effective_date, ImageRecord.id)
        )).all()
        if not rows:
            return {}
        shown = await self._in_scope({r[1] for r in rows} - page_ids, scope)
        out: dict[int, list[tuple[int, int | None]]] = {}
        for lead, iid, post in rows:
            if iid in shown:
                out.setdefault(lead, []).append((iid, post))
        return out

    async def timeline(
        self,
        tag_ids: list[int] | None = None,
        post_id: int | None = None,
        artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False,
        no_artist: bool = False,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> list[TimelineBucket]:
        eff = _effective_date_col()
        year_col = func.date_part("year", eff).label("yr")
        month_col = func.date_part("month", eff).label("mo")
        stmt = select(
            year_col, month_col, func.count(ImageRecord.id).label("cnt")
        )
        stmt = _outer_join_primary_post(stmt)
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )
        stmt = self._apply_scope(
            stmt, tag_ids=tag_ids, post_id=post_id,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, hidden_tag_ids=hidden,
            collection_id=collection_id, words=words,
        )
        stmt = stmt.group_by(year_col, month_col).order_by(year_col.desc(), month_col.desc())
        rows = (await self.session.execute(stmt)).all()
        return [TimelineBucket(year=int(r.yr), month=int(r.mo), count=int(r.cnt)) for r in rows]

    async def jump_cursor(
        self, year: int, month: int, tag_ids: list[int] | None = None,
        post_id: int | None = None, artist_id: int | None = None,
        media_type: str | None = None, sort: str = "newest",
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None, untagged: bool = False,
        no_artist: bool = False, date_from: datetime | None = None,
        date_to: datetime | None = None, include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> str | None:
        """Returns a cursor that, when passed to scroll() with the same sort,
        positions at the first image of the given year-month. None if the
        bucket is empty.
        """
        from sqlalchemy import extract

        eff = _effective_date_col()
        stmt = select(ImageRecord, eff.label("eff")).options(WITHOUT_EMBEDDING).where(
            extract("year", eff) == year,
            extract("month", eff) == month,
        )
        stmt = _outer_join_primary_post(stmt)
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )
        stmt = self._apply_scope(
            stmt, tag_ids=tag_ids, post_id=post_id,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, hidden_tag_ids=hidden,
            collection_id=collection_id, words=words,
        )
        descending = sort != "oldest"
        if descending:
            stmt = stmt.order_by(eff.desc(), ImageRecord.id.desc())
        else:
            stmt = stmt.order_by(eff.asc(), ImageRecord.id.asc())
        first = (await self.session.execute(stmt.limit(1))).first()
        if first is None:
            return None
        record, eff_date = first
        # Cursor is exclusive; nudge the id one past the boundary row (in the
        # scan direction) so the row itself is the first result of scroll().
        boundary = record.id + 1 if descending else record.id - 1
        return encode_cursor(eff_date, boundary)

    async def count(
        self, *, since: datetime | None = None,
        tag_ids: list[int] | None = None,
        post_id: int | None = None, artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False, no_artist: bool = False,
        date_from: datetime | None = None, date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> tuple[int, int | None]:
        """How many pictures the filter matches, and how many of those came
        into the library after `since` (None when `since` is None). A saved
        search shows both."""
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )
        total = func.count(ImageRecord.id)
        new = (
            func.count(ImageRecord.id).filter(ImageRecord.created_at > since)
            if since is not None else None
        )
        stmt = self._apply_scope(
            select(total) if new is None else select(total, new),
            tag_ids=tag_ids, post_id=post_id,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, hidden_tag_ids=hidden,
            collection_id=collection_id, words=words,
        )
        row = (await self.session.execute(stmt)).one()
        return int(row[0]), (int(row[1]) if new is not None else None)

    async def related_tags(
        self, *, limit: int = RELATED_TAG_LIMIT,
        tag_ids: list[int] | None = None,
        post_id: int | None = None, artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False, no_artist: bool = False,
        date_from: datetime | None = None, date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> RelatedTags:
        """The tags most characteristic of the filter's results (see
        rank_related), leaving out the tags the filter already names and the
        hidden presentation tags."""
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )
        scope = self._apply_scope(
            select(ImageRecord.id),
            tag_ids=tag_ids, post_id=post_id,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, hidden_tag_ids=hidden,
            collection_id=collection_id, words=words,
        )
        # One past the cap tells a capped sample from results that fit.
        sample = (
            scope.order_by(ImageRecord.id.desc()).limit(RELATED_SAMPLE + 1).subquery()
        )
        counted = (await self.session.execute(
            select(func.count()).select_from(sample)
        )).scalar_one()
        sampled = counted > RELATED_SAMPLE
        if sampled:
            sample = (
                scope.order_by(ImageRecord.id.desc()).limit(RELATED_SAMPLE).subquery()
            )
            counted = RELATED_SAMPLE
        if counted == 0:
            return RelatedTags(tags=[], counted=0, sampled=False)

        named = set(tag_ids or []) | set(tag_exclude or []) | set(hidden or [])
        for group in tag_or_groups or []:
            named.update(group)
        tally = func.count().label("n")
        where = [image_tag.c.image_record_id.in_(select(sample.c.id))]
        if named:
            where.append(image_tag.c.tag_id.notin_(named))
        cand = (
            select(image_tag.c.tag_id, tally)
            .where(*where)
            .group_by(image_tag.c.tag_id)
            .having(func.count() >= 2)
            .order_by(tally.desc(), image_tag.c.tag_id)
            .limit(RELATED_CANDIDATES)
        )
        counts = dict((await self.session.execute(cand)).all())
        if not counts:
            return RelatedTags(tags=[], counted=counted, sampled=sampled)

        library = dict((await self.session.execute(
            select(image_tag.c.tag_id, func.count())
            .where(image_tag.c.tag_id.in_(list(counts)))
            .group_by(image_tag.c.tag_id)
        )).all())
        library_total = (await self.session.execute(
            select(func.count(ImageRecord.id))
        )).scalar_one()
        ranked = rank_related(counts, library, counted, library_total)[:limit]
        if not ranked:
            return RelatedTags(tags=[], counted=counted, sampled=sampled)
        tags = {
            t.id: t for t in (await self.session.execute(
                select(Tag).where(Tag.id.in_([tid for tid, _ in ranked]))
            )).scalars()
        }
        return RelatedTags(
            tags=[
                RelatedTag(
                    id=tid, name=tags[tid].name,
                    kind=getattr(tags[tid].kind, "value", tags[tid].kind),
                    count=counts[tid],
                )
                for tid, _score in ranked if tid in tags
            ],
            counted=counted, sampled=sampled,
        )

    async def facets(
        self, *, tag_ids: list[int] | None = None,
        post_id: int | None = None, artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False, no_artist: bool = False,
        date_from: datetime | None = None, date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> GalleryFacets:
        """Live facet counts scoped to the current filter. Each facet GROUP is
        computed with all OTHER active filters applied but its OWN selection
        ignored ("minus-self"), so sibling options stay visible/switchable.
        No outer join is needed — every clause is a correlated EXISTS or a
        column predicate on ImageRecord.
        """
        _require_single_filter(
            tag_ids, post_id, artist_id, tag_or_groups, tag_exclude,
        )
        hidden = await self._hidden_tag_ids(
            include_hidden, tag_ids, tag_or_groups,
        )
        common = {
            "tag_ids": tag_ids, "post_id": post_id,
            "artist_id": artist_id, "media_type": media_type,
            "tag_or_groups": tag_or_groups, "tag_exclude": tag_exclude,
            "hidden_tag_ids": hidden, "collection_id": collection_id,
            "words": words,
        }

        # total — the full active filter (the headline result count).
        total = (await self.session.execute(
            self._apply_scope(
                select(func.count(ImageRecord.id)), **common,
                platform=platform, untagged=untagged, no_artist=no_artist,
                date_from=date_from, date_to=date_to,
            )
        )).scalar_one()

        # platforms — scope minus the platform selection. Inner-join
        # provenance→source and COUNT(DISTINCT image) per platform (a
        # cross-posted image counts under each of its platforms).
        plat_scope = {
            **common, "untagged": untagged, "no_artist": no_artist,
            "date_from": date_from, "date_to": date_to,
        }
        src = aliased(Source)
        plat_stmt = (
            select(src.platform, func.count(distinct(ImageRecord.id)))
            .select_from(ImageRecord)
            .join(ImageProvenance, ImageProvenance.image_record_id == ImageRecord.id)
            .join(src, src.id == ImageProvenance.source_id)
        )
        plat_stmt = self._apply_scope(plat_stmt, **plat_scope).group_by(src.platform)
        platforms = [
            {"value": p, "count": c}
            for p, c in (await self.session.execute(plat_stmt)).all()
        ]
        # Unsourced (filesystem) bucket — same minus-platform scope.
        unsourced = (await self.session.execute(
            self._apply_scope(
                select(func.count(ImageRecord.id)), **plat_scope,
                platform=UNSOURCED_PLATFORM,
            )
        )).scalar_one()
        if unsourced:
            platforms.append({"value": None, "count": unsourced})

        # curation flags — each minus its OWN flag.
        untagged_count = (await self.session.execute(
            self._apply_scope(
                select(func.count(ImageRecord.id)), **common,
                platform=platform, no_artist=no_artist,
                date_from=date_from, date_to=date_to, untagged=True,
            )
        )).scalar_one()
        no_artist_count = (await self.session.execute(
            self._apply_scope(
                select(func.count(ImageRecord.id)), **common,
                platform=platform, untagged=untagged,
                date_from=date_from, date_to=date_to, no_artist=True,
            )
        )).scalar_one()

        # date bounds — scope minus the date params (those drive the picker).
        eff = _effective_date_col()
        dmin, dmax = (await self.session.execute(
            self._apply_scope(
                select(func.min(eff), func.max(eff)), **common,
                platform=platform, untagged=untagged, no_artist=no_artist,
            )
        )).one()

        return GalleryFacets(
            total=total, platforms=platforms,
            untagged=untagged_count, no_artist=no_artist_count,
            date_min=dmin, date_max=dmax,
        )

    async def similar(
        self, image_id: int, limit: int = 100, *,
        tag_ids: list[int] | None = None, artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False, no_artist: bool = False,
        date_from: datetime | None = None, date_to: datetime | None = None,
        exclude_wip: bool = False,
        reach: float = 0.0, exclude_ids: list[int] | None = None,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> list[GalleryImage] | None:
        """Visual "more like this": images near `image_id`'s SigLIP embedding
        (pgvector, HNSW-indexed — alembic 0036), then DIVERSIFIED so the result
        doesn't collapse into one cluster. No ML inference here.

        Pure nearest-cosine piles up near-identical images — a reposted banner
        fills the whole grid, and once you wander into a B&W / comic-panel
        cluster every neighbour is more of the same with no way back to colour
        (operator-reported 2026-06-30). So we pull a WIDER candidate pool, then:
          1. collapse near-duplicate pHashes (and drop clones of the anchor),
          2. MMR re-rank — pick for closeness-to-anchor but penalise similarity
             to what's already picked, so the result SPANS clusters.

        Returns None if the source doesn't exist (→ 404), [] if it has no
        embedding. Composes with the scope filters (AND); REPLACES the date sort.
        """
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        src = await self.session.get(ImageRecord, image_id)
        if src is None or not await visibility.can_see_image(
            self.session, image_id, self.viewer,
        ):
            return None
        if src.siglip_embedding is None:
            return []

        # Over-fetch so diversification has clusters to spread across — without a
        # wide pool there's nothing but the near-dupes to choose from. Widened
        # (5×→8×, cap 200→400) so the stronger MMR has genuinely distinct
        # neighbourhoods to reach into for more variance.
        # Explore's reach>0 widens it a LOT more: in a dense signature the
        # nearest few hundred are all near-identical, so far-enough candidates only
        # exist deeper in the ranked pool. _reach_sample then strides across them.
        if reach > 0:
            pool_n = min(1000, max(limit * 25, 100))
        else:
            pool_n = min(400, max(limit * 8, 100))
        distance = ImageRecord.siglip_embedding.cosine_distance(src.siglip_embedding)
        eff = _effective_date_col()
        stmt = select(ImageRecord, Post.post_date, eff.label("eff"))
        stmt = _outer_join_primary_post(stmt)
        # Chrome (banner) clusters on UI rather than content, so near any one
        # of them they'd fill the grid → excluded from CANDIDATES always (the anchor
        # itself may be a banner). PROCESS art (wip / editor screenshot) stays
        # surfaced here by default (real content; only the training pipelines exclude
        # it), but the Explore rabbit-hole passes exclude_wip to also drop the whole
        # process group so a browse doesn't keep surfacing work-in-progress
        # (editor screenshot rides with wip here).
        excluded_system_tags = CHROME_SYSTEM_TAGS
        if exclude_wip:
            excluded_system_tags = (*CHROME_SYSTEM_TAGS, *PROCESS_SYSTEM_TAGS)
        presentation = (
            select(image_tag.c.image_record_id)
            .join(Tag, Tag.id == image_tag.c.tag_id)
            .where(
                Tag.is_system.is_(True),
                Tag.name.in_(excluded_system_tags),
            )
        )
        stmt = stmt.where(
            ImageRecord.siglip_embedding.is_not(None),
            ImageRecord.id != image_id,
            ImageRecord.id.not_in(presentation),
        )
        # Anti-revisit: the Explore walk passes its breadcrumb so already-
        # walked images aren't re-served as neighbours — → can't loop you back in.
        if exclude_ids:
            stmt = stmt.where(ImageRecord.id.not_in(exclude_ids))
        stmt = self._apply_scope(
            stmt, tag_ids=tag_ids, post_id=None,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, collection_id=collection_id,
            words=words,
        )
        stmt = stmt.order_by(distance.asc()).limit(pool_n)
        rows = (await self.session.execute(stmt)).all()
        # Explore reach: stride across an outward-growing distance span so the pool
        # handed to MMR spans near→mid-far, not just the tight cluster.
        if reach > 0:
            rows = _reach_sample(rows, limit, reach)
        rows = _diversify_similar(src, rows, limit)
        artists = await _artists_for(self.session, [r[0].id for r in rows])
        return _gallery_images(rows, artists)

    async def describe(
        self, vector: list[float], limit: int = 200, *,
        tag_ids: list[int] | None = None, artist_id: int | None = None,
        media_type: str | None = None,
        tag_or_groups: list[list[int]] | None = None,
        tag_exclude: list[int] | None = None,
        platform: str | None = None,
        untagged: bool = False, no_artist: bool = False,
        date_from: datetime | None = None, date_to: datetime | None = None,
        include_hidden: bool = False,
        collection_id: int | None = None,
        words: str | None = None,
    ) -> list[GalleryImage]:
        """Search by description: pictures ranked by how close their SigLIP
        embedding is to `vector`, the text encoder's vector for the typed
        description (services/ml/text_encoder.py). Composes with the scope
        filters (AND) and replaces the date sort. Bounded top-N, no cursor.

        There is no similarity floor: SigLIP's text-to-image cosine sits in a
        narrow band whose position differs from one description to the next,
        so a fixed cut-off would hide everything for some descriptions and
        nothing for others. The best `limit` matches are returned instead."""
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500")
        hidden = await self._hidden_tag_ids(include_hidden, tag_ids, tag_or_groups)
        distance = ImageRecord.siglip_embedding.cosine_distance(vector)
        stmt = select(ImageRecord, Post.post_date, _effective_date_col().label("eff"))
        stmt = _outer_join_primary_post(stmt)
        stmt = stmt.where(ImageRecord.siglip_embedding.is_not(None))
        stmt = self._apply_scope(
            stmt, tag_ids=tag_ids, post_id=None,
            artist_id=artist_id, media_type=media_type,
            tag_or_groups=tag_or_groups, tag_exclude=tag_exclude,
            hidden_tag_ids=hidden,
            platform=platform, untagged=untagged, no_artist=no_artist,
            date_from=date_from, date_to=date_to, collection_id=collection_id,
            words=words,
        )
        stmt = stmt.order_by(distance.asc()).limit(limit)
        rows = (await self.session.execute(stmt)).all()
        artists = await _artists_for(self.session, [r[0].id for r in rows])
        return _gallery_images(rows, artists)

    async def get_image_with_tags(self, image_id: int) -> dict | None:
        record = await self.session.get(ImageRecord, image_id)
        if record is None or not await visibility.can_see_image(
            self.session, image_id, self.viewer,
        ):
            return None
        # Self-join Tag to resolve a character's fandom NAME (not just id) so the
        # modal chip can label it without an N+1 (shared tag_query helpers).
        fandom_alias = fandom_join_alias()
        # source drives the auto-applied badge; confirmed = operator affirmed the
        # tag (positive + retraction-shielded).
        confirmed = exists().where(
            TagPositiveConfirmation.image_record_id == image_id,
            TagPositiveConfirmation.tag_id == Tag.id,
        ).label("confirmed")
        tag_stmt = (
            select(*tag_columns(fandom_alias), image_tag.c.source, confirmed)
            .select_from(
                Tag.__table__
                .join(image_tag, image_tag.c.tag_id == Tag.id)
                .outerjoin(fandom_alias, Tag.fandom_id == fandom_alias.c.id)
            )
            .where(image_tag.c.image_record_id == image_id)
            .order_by(Tag.kind.asc(), Tag.name.asc())
        )
        tags = (await self.session.execute(tag_stmt)).all()
        # Fetch the canonical post.post_date for this image (if any) so
        # the modal can show "Posted on <date>" alongside import date.
        posted_at = None
        if record.primary_post_id is not None:
            posted_at = (await self.session.execute(
                select(Post.post_date).where(Post.id == record.primary_post_id)
            )).scalar_one_or_none()
        neighbors = await self._neighbors(record)
        # Direct artist FK — used by the modal's ProvenancePanel as a
        # fallback when ImageProvenance is empty (i.e., filesystem-
        # imported images without a post-track provenance row). The
        # source of truth for richer post-level data is still
        # ImageProvenance/Post; this is just the "we at least know who
        # made it" line.
        artist = None
        if record.artist_id is not None:
            artist = await self.session.get(Artist, record.artist_id)
        return {
            "id": record.id,
            "path": record.path,
            "sha256": record.sha256,
            "mime": record.mime,
            "width": record.width,
            "height": record.height,
            "size_bytes": record.size_bytes,
            "integrity_status": record.integrity_status,
            "kept_from_viewers": record.kept_from_viewers,
            # Phase 3: lets the modal hide the "Related"/find-similar surface
            # for images that have no embedding yet (videos / pending ML).
            "has_embedding": record.siglip_embedding is not None,
            "created_at": record.created_at.isoformat(),
            "posted_at": posted_at.isoformat() if posted_at else None,
            "thumbnail_url": thumbnail_url(record.thumbnail_path, record.sha256, record.mime),
            "image_url": image_url(record.path),
            "artist": (
                {"id": artist.id, "name": artist.name, "slug": artist.slug}
                if artist is not None else None
            ),
            "tags": [serialize_tag(t) for t in tags],
            "neighbors": neighbors,
        }

    async def _neighbors(self, record: ImageRecord) -> dict:
        # The boundary image's sort key is materialized on the row now
        # (alembic 0035) — read it directly instead of re-deriving COALESCE
        # via an extra Post lookup.
        boundary_eff = record.effective_date

        eff = _effective_date_col()
        prev_stmt = _outer_join_primary_post(
            select(ImageRecord.id).where(
                or_(
                    eff > boundary_eff,
                    and_(
                        eff == boundary_eff,
                        ImageRecord.id > record.id,
                    ),
                )
            )
        ).order_by(eff.asc(), ImageRecord.id.asc()).limit(1)
        prev_stmt = visibility.scope(prev_stmt, self.viewer)
        next_stmt = _outer_join_primary_post(
            select(ImageRecord.id).where(
                or_(
                    eff < boundary_eff,
                    and_(
                        eff == boundary_eff,
                        ImageRecord.id < record.id,
                    ),
                )
            )
        ).order_by(eff.desc(), ImageRecord.id.desc()).limit(1)
        next_stmt = visibility.scope(next_stmt, self.viewer)
        prev_id = (await self.session.execute(prev_stmt)).scalar_one_or_none()
        next_id = (await self.session.execute(next_stmt)).scalar_one_or_none()
        return {"prev_id": prev_id, "next_id": next_id}


def _group_by_year_month(
    images: list[GalleryImage],
) -> list[tuple[int, int, list[int]]]:
    """Group by effective_date's year/month so migrated content surfaces
    in the publish-date buckets, not the FC-scan-date bucket."""
    groups: list[tuple[int, int, list[int]]] = []
    for img in images:
        y, m = img.effective_date.year, img.effective_date.month
        if groups and groups[-1][0] == y and groups[-1][1] == m:
            groups[-1][2].append(img.id)
        else:
            groups.append((y, m, [img.id]))
    return groups
