"""Merging two artists that are one creator.

An upstream service can name a creator differently from Curator (by handle,
`wrenfieldart`, rather than display name, `Wrenfield`), and an import then files
some of the creator's pictures under a second artist. Merging artist B
(`gone`) into artist A (`keep`) makes them one again:

- **Shared posts fold.** A post B holds that A also holds (same platform and
  post id) is one post. Its pictures, provenance, attachments, links, series
  suggestions and download events move onto A's copy. A's copy takes any
  title, description, address or date it lacks from B's. Then B's copy goes.
- **Shared sources fold** the same way: a source of B with A's platform and
  address gives its posts and its seen and failed media to A's.
- **Everything else moves** to A: posts, sources, pictures, attachments,
  links, series proposals, membership suggestions and the last-visit time.
- **A keeps its name, slug and settings.** It stays a subscription if either
  artist was one.
- **B's name and slug become aliases of A**, and so do any aliases B had, so
  a later import that names B finds A.
- **B is deleted.**

Files stay where they are on disk: every reader finds a picture through its
recorded path, not its folder name.

Everything runs as a few set-based statements in the caller's transaction,
so a merge of thousands of shared posts takes one request, and a merge that
fails part-way changes nothing.
"""

from __future__ import annotations

import unicodedata

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ArtistAlias
from .artist_profile import fill_from


class ArtistMergeError(ValueError):
    """A merge that cannot be done; the message says why."""


def fold_artist_name(name: str) -> str:
    """One key for the spellings of a name: case, spaces and punctuation
    removed, letters and digits of any script kept, so "KASUGA MINORI",
    "kasuga-minori" and "KasugaMinori" share a key, and a Japanese name keeps
    one."""
    s = unicodedata.normalize("NFKC", name or "").casefold()
    return "".join(ch for ch in s if ch.isalnum())


# Pairs a post of `gone` with the post of `keep` that is the same post: the
# same platform and post id, or, for a post with neither platform nor
# source, the same post id.
_MAP_POSTS = """
CREATE TEMP TABLE _merge_posts ON COMMIT DROP AS
SELECT b.id AS gone, a.id AS keep
FROM post b JOIN post a
  ON a.artist_id = :keep AND b.artist_id = :gone
 AND a.external_post_id = b.external_post_id
 AND (a.platform = b.platform
      OR (a.platform IS NULL AND b.platform IS NULL
          AND a.source_id IS NULL AND b.source_id IS NULL))
"""

_MAP_SOURCES = """
CREATE TEMP TABLE _merge_sources ON COMMIT DROP AS
SELECT b.id AS gone, a.id AS keep
FROM source b JOIN source a
  ON a.artist_id = :keep AND b.artist_id = :gone
 AND a.platform = b.platform AND a.url = b.url
"""


def _move_unique(table: str, col: str, other: str, mapping: str) -> list[str]:
    """Statements moving `table.col` from each mapped `gone` id to its `keep`
    id, except where `keep` already has a row with the same `other`; those
    rows are duplicates and are deleted."""
    return [
        f"""UPDATE {table} t SET {col} = m.keep FROM {mapping} m
            WHERE t.{col} = m.gone AND NOT EXISTS (
              SELECT 1 FROM {table} x WHERE x.{col} = m.keep AND x.{other} = t.{other})""",
        f"DELETE FROM {table} WHERE {col} IN (SELECT gone FROM {mapping})",
    ]


_FOLD_POSTS = [
    "UPDATE image_record i SET primary_post_id = m.keep FROM _merge_posts m"
    " WHERE i.primary_post_id = m.gone",
    *_move_unique("image_provenance", "post_id", "image_record_id", "_merge_posts"),
    *_move_unique("post_attachment", "post_id", "sha256", "_merge_posts"),
    *_move_unique("series_suggestion", "post_id", "series_tag_id", "_merge_posts"),
    "UPDATE post p SET absorbed_by_post_id = m.keep FROM _merge_posts m"
    " WHERE p.absorbed_by_post_id = m.gone",
    """UPDATE post a SET
         post_title = COALESCE(a.post_title, b.post_title),
         description = COALESCE(a.description, b.description),
         post_url = COALESCE(a.post_url, b.post_url),
         post_date = COALESCE(a.post_date, b.post_date)
       FROM _merge_posts m JOIN post b ON b.id = m.gone
       WHERE a.id = m.keep""",
    "DELETE FROM post WHERE id IN (SELECT gone FROM _merge_posts)",
]

_FOLD_SOURCES = [
    "UPDATE post p SET source_id = m.keep FROM _merge_sources m WHERE p.source_id = m.gone",
    "UPDATE image_provenance ip SET source_id = m.keep FROM _merge_sources m"
    " WHERE ip.source_id = m.gone",
    "DELETE FROM source WHERE id IN (SELECT gone FROM _merge_sources)",
]

_MOVE_REST = [
    "UPDATE source SET artist_id = :keep WHERE artist_id = :gone",
    "UPDATE post SET artist_id = :keep WHERE artist_id = :gone",
    "UPDATE image_record SET artist_id = :keep WHERE artist_id = :gone",
    "UPDATE post_attachment SET artist_id = :keep WHERE artist_id = :gone",
    """UPDATE series_proposal t SET artist_id = :keep WHERE artist_id = :gone
       AND NOT EXISTS (SELECT 1 FROM series_proposal x
                       WHERE x.artist_id = :keep AND x.key = t.key)""",
    "DELETE FROM series_proposal WHERE artist_id = :gone",
    """UPDATE artist_visit SET artist_id = :keep WHERE artist_id = :gone
       AND NOT EXISTS (SELECT 1 FROM artist_visit WHERE artist_id = :keep)""",
    "DELETE FROM artist_visit WHERE artist_id = :gone",
    "UPDATE artist_alias SET artist_id = :keep WHERE artist_id = :gone",
]

_COUNTS = """
SELECT
  (SELECT count(*) FROM image_record WHERE artist_id = :gone) AS pictures,
  (SELECT count(*) FROM post WHERE artist_id = :gone) AS posts,
  (SELECT count(*) FROM post b JOIN post a
     ON a.artist_id = :keep AND b.artist_id = :gone
    AND a.external_post_id = b.external_post_id
    AND (a.platform = b.platform
         OR (a.platform IS NULL AND b.platform IS NULL
             AND a.source_id IS NULL AND b.source_id IS NULL))) AS shared_posts,
  (SELECT count(*) FROM source WHERE artist_id = :gone) AS sources,
  (SELECT count(*) FROM source b JOIN source a
     ON a.artist_id = :keep AND b.artist_id = :gone
    AND a.platform = b.platform AND a.url = b.url) AS shared_sources,
  (SELECT count(*) FROM post_attachment WHERE artist_id = :gone) AS attachments
"""


class ArtistMergeService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _pair(self, gone_id: int, keep_id: int) -> tuple[Artist, Artist]:
        if gone_id == keep_id:
            raise ArtistMergeError("an artist can't be merged into itself")
        gone = await self.session.get(Artist, gone_id)
        keep = await self.session.get(Artist, keep_id)
        if gone is None or keep is None:
            raise ArtistMergeError(f"artist {gone_id if gone is None else keep_id} not found")
        return gone, keep

    @staticmethod
    def _side(a: Artist) -> dict:
        return {"id": a.id, "name": a.name, "slug": a.slug}

    async def preview(self, gone_id: int, keep_id: int) -> dict:
        """What merging `gone` into `keep` would move, without moving it."""
        gone, keep = await self._pair(gone_id, keep_id)
        row = (await self.session.execute(
            text(_COUNTS), {"gone": gone.id, "keep": keep.id},
        )).mappings().one()
        return {"gone": self._side(gone), "keep": self._side(keep), **dict(row)}

    async def save_alias(self, name: str, artist_id: int) -> None:
        """Point `name` at the artist. An alias already taken by another
        artist moves to this one."""
        key = fold_artist_name(name)
        if not key:
            return
        stmt = pg_insert(ArtistAlias).values(key=key, artist_id=artist_id, name=name[:255])
        await self.session.execute(stmt.on_conflict_do_update(
            index_elements=["key"], set_={"artist_id": artist_id},
        ))

    async def merge(self, gone_id: int, keep_id: int) -> dict:
        """Merge artist `gone` into artist `keep` and return what moved. Does
        not commit. Who sees the merged artist is `keep`'s releases: `gone`'s
        go with it, so a merge never opens `keep`'s pictures wider."""
        counts = await self.preview(gone_id, keep_id)
        gone, keep = await self._pair(gone_id, keep_id)
        params = {"gone": gone.id, "keep": keep.id}
        run = self.session.execute
        for table in ("_merge_posts", "_merge_sources"):
            await run(text(f"DROP TABLE IF EXISTS {table}"))
        await run(text(_MAP_POSTS), params)
        for sql in _FOLD_POSTS:
            await run(text(sql), params)
        await run(text(_MAP_SOURCES), params)
        for sql in _FOLD_SOURCES:
            await run(text(sql), params)
        for sql in _MOVE_REST:
            await run(text(sql), params)

        gone_name, gone_slug = gone.name, gone.slug
        if not keep.notes and gone.notes:
            keep.notes = gone.notes
        fill_from(keep, gone)
        await self.session.flush()
        # Plain SQL: the ORM cascade would act on a sources collection that
        # the statements above have already emptied.
        self.session.expunge(gone)
        await run(text("DELETE FROM artist WHERE id = :gone"), params)
        for name in (gone_name, gone_slug):
            if fold_artist_name(name) != fold_artist_name(keep.name):
                await self.save_alias(name, keep.id)
        await self.session.flush()
        return {**counts, "merged": True}
