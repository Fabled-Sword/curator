"""Finding the artist a name belongs to, before creating a new one.

An import names its artist after the folder the files arrive in, or after
the name a sidecar gives. Upstream services spell one creator several ways
(`Wrenfield`, `wrenfieldart`, `KASUGA MINORI`, `KasugaMinori`), so matching
the slug alone files part of a creator's work under a second artist.
`find_artist` tries, in order:

1. **the slug** the name makes;
2. **an alias** (`artist_alias`): a name the operator merged into an artist,
   or one this resolver learned in step 4;
3. **the folded name**: one existing artist whose name or slug folds to the
   same key (case, spaces and punctuation removed). Two artists sharing a key
   are left alone, because that pair is for the operator to judge;
4. **the post the sidecar names**: when the file's (platform, post id) is
   already a post of exactly one artist, the file belongs to that artist.
   That artist then gets the name as an alias, so the rest of the folder
   resolves in step 2.

The caller creates a new artist only when all four fail.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..models import Artist, ArtistAlias, Post
from ..utils.slug import slugify
from .artist_merge import fold_artist_name

# What a file's record says about the post it belongs to: (platform, post id).
PostKey = tuple[str, str]


class FoldIndex:
    """Folded artist names and slugs, mapped to the one artist holding each.
    Built once per import and updated as artists are created, so the fold
    step costs no query per file."""

    def __init__(self, session: Session):
        self._by_key: dict[str, int | None] = {}
        for aid, name, slug in session.execute(select(Artist.id, Artist.name, Artist.slug)):
            self.add(aid, name, slug)

    def add(self, artist_id: int, *names: str) -> None:
        for n in names:
            key = fold_artist_name(n)
            if not key:
                continue
            held = self._by_key.get(key, artist_id)
            # A key two artists share points at neither.
            self._by_key[key] = artist_id if held == artist_id else None

    def get(self, name: str) -> int | None:
        return self._by_key.get(fold_artist_name(name))


def _post_artist(session: Session, key: PostKey) -> int | None:
    platform, post_id = key
    ids = session.execute(
        select(Post.artist_id).where(
            Post.platform == platform, Post.external_post_id == post_id,
        ).distinct().limit(2)
    ).scalars().all()
    return ids[0] if len(ids) == 1 else None


def learn_alias(session: Session, name: str, artist_id: int) -> None:
    """Point `name` at the artist, unless the name is already an alias."""
    key = fold_artist_name(name)
    if key:
        session.execute(pg_insert(ArtistAlias).values(
            key=key, artist_id=artist_id, name=name[:255],
        ).on_conflict_do_nothing(index_elements=["key"]))


def find_artist(
    session: Session, names: Iterable[str], *,
    post_key: Callable[[], PostKey | None] | None = None,
    folds: FoldIndex | None = None,
) -> Artist | None:
    """The existing artist that `names` (the folder name first, then the
    name the record gives) or the post the file belongs to points at, or
    None. `post_key` is asked only when no name matches, so the record is read
    only for a would-be new artist."""
    names = [n.strip() for n in names if n and n.strip()]
    for n in names:
        slug = slugify(n)
        # A name in a script the slug can't spell slugs to "untitled", which
        # says nothing about who it is.
        if slug == "untitled" and fold_artist_name(n) != "untitled":
            continue
        found = session.execute(
            select(Artist).where(Artist.slug == slug)
        ).scalar_one_or_none()
        if found is not None:
            return found
    keys = [k for k in (fold_artist_name(n) for n in names) if k]
    if keys:
        aid = session.execute(
            select(ArtistAlias.artist_id).where(ArtistAlias.key.in_(keys)).limit(1)
        ).scalar()
        if aid is not None:
            return session.get(Artist, aid)
    folds = folds if folds is not None else FoldIndex(session)
    for n in names:
        if (aid := folds.get(n)) is not None:
            return session.get(Artist, aid)
    key = post_key() if post_key is not None else None
    if key is not None and (aid := _post_artist(session, key)) is not None:
        for n in names:
            learn_alias(session, n, aid)
        return session.get(Artist, aid)
    return None
