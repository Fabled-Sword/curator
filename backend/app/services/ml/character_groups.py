"""Look-alike groups: figures on pictures with no character tag, grouped by
CCIP likeness, so a character the operator hasn't named yet can be named once
for a whole group.

## How a group is found

1. **Scope.** Figure regions with a CCIP vector on still pictures that carry
   no character tag and no system tag. A picture folded under an earlier copy
   (`image_variant`) is left out, so a repost never counts twice.
2. **Links.** Each figure's nearest figures on other pictures (top
   `NEIGHBOURS`, blocked so memory stays flat as the library grows). Two
   figures link when their cosine reaches `LINK`.
3. **Components** of the figure graph. A group is of figures, so a picture
   of two characters can sit in both their groups instead of joining them.
4. **Splitting.** A component spanning more than `MAX_PICTURES` pictures,
   or whose pictures are on average less alike than `COHESION`, is split
   again using only its stronger links (`SPLIT_STEPS`). Low thresholds chain
   distinct characters into one large mixed component; the re-split takes the
   chain apart at its weakest links.
5. **Keeping.** A group needs `MIN_PICTURES` pictures from at least
   `MIN_POSTS` posts. Groups rank by pictures, then by artists.

Measured on the single-character pictures the operator tagged: linking at
0.88 puts about 85% of the grouped pictures in a group of one character, with
a false link between two characters by the same artist on 0.06% of pairs.
Below 0.88 components chain into mixed groups of hundreds. Of the groups that
reach five pictures from two posts, about 5 in 6 are one character; the
review lets the operator take a wrong picture out.

## What a group carries

The near character: the existing character whose references the group's
figures resemble most, with that score, so the review can ask "Is this your
X?". The tagger's name votes: how many of the group's pictures each tagger
name was guessed on, for pre-naming. Neither ever applies a tag.

## Rebuilds

Every run recomputes the groups and then replaces the pending proposals in
one transaction, so a run killed part-way leaves the previous proposals as
they were. A proposal the operator named or dismissed is a decision and is
kept: a new group that is mostly the same pictures as a dismissed one is not
proposed again, and a picture removed from a group never rejoins it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import delete, exists, func, select
from sqlalchemy.orm import Session

from ...models import (
    CharacterProposal,
    CharacterProposalExclusion,
    ImageRecord,
    ImageRegion,
    ImageVariant,
    MLSettings,
    Tag,
    TagKind,
)
from ...models.tag import image_tag

LINK = 0.88
SPLIT_STEPS = (0.90, 0.92, 0.95)
MAX_PICTURES = 30
COHESION = 0.80
MIN_PICTURES = 5
MIN_POSTS = 2
NEIGHBOURS = 20

# Rows of the score matrix held at once: ROW_BLOCK x COL_BLOCK float32 is
# 160 MB at these sizes.
ROW_BLOCK = 2000
COL_BLOCK = 20000

# A new group is the same as an earlier proposal when at least this share of
# the smaller of the two is the same pictures.
SAME_GROUP = 0.5

NAME_VOTES_KEPT = 3

PENDING, NAMED, DISMISSED = "pending", "named", "dismissed"


# ── Pure grouping ─────────────────────────────────────────────────────────────


def figure_links(X, owner, np, *, threshold=LINK, k=NEIGHBOURS,
                 row_block=ROW_BLOCK, col_block=COL_BLOCK):
    """Figure pairs on different pictures whose cosine reaches `threshold`.

    `X` is (n_figures, dim), L2-normalised; `owner[i]` is figure i's picture
    index. Each figure keeps its `k` nearest figures on other pictures, so the
    number of links grows with the figures, not with their square. Returns
    (a, b, score) arrays with a < b, one row per figure pair."""
    n = X.shape[0]
    found_r, found_c, found_s = [], [], []
    for r0 in range(0, n, row_block):
        r1 = min(n, r0 + row_block)
        rows_own = owner[r0:r1, None]
        cand_r, cand_c, cand_s = [], [], []
        for c0 in range(0, n, col_block):
            c1 = min(n, c0 + col_block)
            S = X[r0:r1] @ X[c0:c1].T
            S[rows_own == owner[None, c0:c1]] = -1.0
            kk = min(k, c1 - c0)
            idx = np.argpartition(-S, kk - 1, axis=1)[:, :kk]
            val = np.take_along_axis(S, idx, axis=1)
            keep = val >= threshold
            if keep.any():
                rr, cc = np.nonzero(keep)
                cand_r.append(rr + r0)
                cand_c.append(idx[rr, cc] + c0)
                cand_s.append(val[rr, cc])
        if not cand_r:
            continue
        rr = np.concatenate(cand_r)
        cc = np.concatenate(cand_c)
        ss = np.concatenate(cand_s)
        # Each row's k best over all column blocks.
        order = np.lexsort((-ss, rr))
        rr, cc, ss = rr[order], cc[order], ss[order]
        first = np.searchsorted(rr, rr, side="left")
        top = (np.arange(len(rr)) - first) < k
        found_r.append(rr[top])
        found_c.append(cc[top])
        found_s.append(ss[top])
    if not found_r:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty, np.empty(0, dtype=np.float32)
    fr = np.concatenate(found_r).astype(np.int64)
    fc = np.concatenate(found_c).astype(np.int64)
    fs = np.concatenate(found_s)
    a, b = np.minimum(fr, fc), np.maximum(fr, fc)
    key = a * n + b
    _, first = np.unique(key, return_index=True)
    return a[first], b[first], fs[first]


def components(nodes, a, b) -> list[list[int]]:
    """Connected components of the graph on `nodes` with edges (a[i], b[i]),
    largest first; a node with no edge is its own component."""
    parent = {int(x): int(x) for x in nodes}

    def find(x: int) -> int:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    for x, y in zip(a.tolist(), b.tolist(), strict=True):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[max(rx, ry)] = min(rx, ry)
    out: dict[int, list[int]] = defaultdict(list)
    for x in parent:
        out[find(x)].append(x)
    return sorted((sorted(m) for m in out.values()), key=lambda m: (-len(m), m[0]))


def cohesion(figs, X, owner, np) -> float:
    """How alike a group's pictures are: the mean, over every pair of its
    pictures, of their best cosine between the group's figures on each."""
    figs = np.asarray(figs)
    figs = figs[np.argsort(owner[figs], kind="stable")]
    own = owner[figs]
    starts = np.flatnonzero(np.r_[True, own[1:] != own[:-1]])
    n = len(starts)
    if n < 2:
        return 1.0
    F = X[figs]
    S = F @ F.T
    S = np.maximum.reduceat(S, starts, axis=0)
    S = np.maximum.reduceat(S, starts, axis=1)
    return float((S.sum() - np.trace(S)) / (n * (n - 1)))


# A loose component this large is not scored for cohesion at the last step:
# its figure-by-figure matrix would not fit in memory, and it is a crowd, not
# a character.
_COHESION_CAP = 2000


def split_groups(a, b, s, X, owner, np, *, link=LINK, steps=SPLIT_STEPS,
                 max_pictures=MAX_PICTURES, floor=COHESION,
                 min_pictures=MIN_PICTURES) -> list[tuple[list[int], list[int], float]]:
    """Figure groups from the links: components at `link`, each one with too
    many pictures, or too loose, split again on its links that reach the next
    of `steps`. Returns (figures, link indices, cohesion) for every group with
    at least `min_pictures` pictures."""
    keep = np.flatnonzero(s >= link)
    nodes = np.unique(np.concatenate([a[keep], b[keep]]))
    label = np.full(X.shape[0], -1, dtype=np.int64)
    work = []
    for c, figs in enumerate(components(nodes, a[keep], b[keep])):
        label[figs] = c
        work.append([figs, [], 0])
    for e, c in zip(keep.tolist(), label[a[keep]].tolist(), strict=True):
        work[c][1].append(e)

    out: list[tuple[list[int], list[int], float]] = []
    while work:
        figs, edges, step = work.pop()
        n_pics = len(np.unique(owner[figs]))
        if n_pics < min_pictures:
            continue
        too_big = n_pics > max_pictures
        if not too_big:
            coh = cohesion(figs, X, owner, np)
            if coh >= floor:
                out.append((figs, edges, coh))
                continue
        if step >= len(steps):
            if too_big and len(figs) <= _COHESION_CAP:
                coh = cohesion(figs, X, owner, np)
                if coh >= floor:
                    out.append((figs, edges, coh))
            continue
        edges = np.asarray(edges, dtype=np.int64)
        strong = edges[s[edges] >= steps[step]]
        parts = components(figs, a[strong], b[strong])
        part_of = {f: i for i, p in enumerate(parts) for f in p}
        sub: list[list[int]] = [[] for _ in parts]
        for e, f in zip(strong.tolist(), a[strong].tolist(), strict=True):
            sub[part_of[f]].append(e)
        work.extend([p, sub[i], step + 1] for i, p in enumerate(parts))
    return out


@dataclass
class Group:
    image_ids: list[int]
    region_ids: list[int]
    cohesion: float
    n_posts: int
    n_artists: int
    near_tag_id: int | None = None
    near_score: float | None = None
    name_votes: list[dict] = field(default_factory=list)
    figures: list[int] = field(default_factory=list, repr=False)


def build_groups(region_ids, image_ids, X, post_of, artist_of, np, **params) -> list[Group]:
    """Look-alike groups from figure vectors, ranked by pictures then artists.

    `region_ids[i]` and `image_ids[i]` are figure i's region and picture; `X`
    is their L2-normalised CCIP vectors. `post_of` and `artist_of` map a
    picture to its post and artist (a picture with no post counts as its own
    post). Groups are of figures, so a picture of two characters can sit in
    both their groups rather than joining the two. Each member's region is its
    figure in the group with the strongest links."""
    pictures, owner = np.unique(np.asarray(image_ids), return_inverse=True)
    if len(pictures) < 2:
        return []
    owner = owner.astype(np.int64)
    link_params = {k: params[k] for k in ("k", "row_block", "col_block") if k in params}
    split_params = {k: params[k] for k in (
        "link", "steps", "max_pictures", "floor", "min_pictures") if k in params}
    min_posts = params.get("min_posts", MIN_POSTS)

    a, b, s = figure_links(
        X, owner, np, threshold=split_params.get("link", LINK), **link_params,
    )
    groups: list[Group] = []
    for figs, edges, coh in split_groups(a, b, s, X, owner, np, **split_params):
        weight: Counter = Counter()
        for e in edges:
            weight[int(a[e])] += float(s[e])
            weight[int(b[e])] += float(s[e])
        best: dict[int, int] = {}
        score: Counter = Counter()
        for f in figs:
            p = int(owner[f])
            score[p] += weight[f]
            if p not in best or weight[f] > weight[best[p]]:
                best[p] = f
        ordered = sorted(best, key=lambda p: (-score[p], int(pictures[p])))
        ids = [int(pictures[p]) for p in ordered]
        posts = {post_of.get(i) or -i for i in ids}
        if len(posts) < min_posts:
            continue
        groups.append(Group(
            image_ids=ids,
            region_ids=[int(region_ids[best[p]]) for p in ordered],
            cohesion=round(coh, 4),
            n_posts=len(posts),
            n_artists=len({artist_of.get(i) for i in ids if artist_of.get(i)}),
            figures=[int(f) for f in figs],
        ))
    groups.sort(key=lambda g: (-len(g.image_ids), -g.n_artists, g.image_ids[0]))
    return groups


# ── Rebuilding the proposals ──────────────────────────────────────────────────

_IN_CHUNK = 5000

# Postgres advisory lock held by a rebuild from its first read to its commit,
# so two rebuilds (the nightly one and one started by hand) never both write
# the same groups as new rows.
_REBUILD_LOCK = 75390001


def _scope():
    """Figure regions the groups are built from: CCIP figures on still
    pictures with no character tag, no system tag, and no earlier copy."""
    char_tagged = (
        select(image_tag.c.image_record_id)
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.kind == TagKind.character)
    )
    hygiene = (
        select(image_tag.c.image_record_id)
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.is_system.is_(True))
    )
    return (
        select(
            ImageRegion.id, ImageRegion.image_record_id, ImageRegion.ccip_embedding,
            ImageRecord.primary_post_id, ImageRecord.artist_id,
        )
        .join(ImageRecord, ImageRecord.id == ImageRegion.image_record_id)
        .where(
            ImageRegion.kind == "figure",
            ImageRegion.frame_time.is_(None),
            ImageRegion.ccip_embedding.is_not(None),
            ~func.coalesce(ImageRecord.mime, "").startswith("video/"),
            ImageRegion.image_record_id.not_in(char_tagged),
            ImageRegion.image_record_id.not_in(hygiene),
            ~exists().where(ImageVariant.image_id == ImageRegion.image_record_id),
        )
    )


def _load(session: Session, np):
    """The scope's figures as (region ids, picture ids, L2-normalised
    vectors, post of picture, artist of picture). The vectors go straight
    into one preallocated array, so a library-sized load holds them once."""
    q = _scope()
    n = session.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    X = np.empty((n, 768), dtype=np.float32)
    rid = np.empty(n, dtype=np.int64)
    iid = np.empty(n, dtype=np.int64)
    post_of: dict[int, int | None] = {}
    artist_of: dict[int, int | None] = {}
    i = 0
    for r in session.execute(q.execution_options(yield_per=5000)):
        if i >= n:
            break
        rid[i], iid[i] = r[0], r[1]
        X[i] = np.asarray(r[2], dtype=np.float32)
        post_of[r[1]] = r[3]
        artist_of[r[1]] = r[4]
        i += 1
    X, rid, iid = X[:i], rid[:i], iid[:i]
    X /= np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-12)
    return rid, iid, X, post_of, artist_of


def _mark_near_characters(session: Session, groups: list[Group], iid, X, np) -> None:
    """Each group's nearest existing character: the one with the highest
    mean, over the group's pictures, of each picture's best cosine between
    its figures in the group and that character's figure references."""
    from .ccip import grouped_char_maxima
    from .character_prototypes import prototype_references

    refs = {t: g for t, g in prototype_references(session).items() if "figure" in g}
    if not refs or not groups:
        return
    tags = list(refs)
    queries, sizes = [], []
    for g in groups:
        on: dict[int, list[int]] = defaultdict(list)
        for f in g.figures:
            on[int(iid[f])].append(f)
        queries.extend({"figure": X[on[p]]} for p in g.image_ids)
        sizes.append(len(g.image_ids))
    charmax = grouped_char_maxima(queries, refs, tags, np)
    at = 0
    for g, n in zip(groups, sizes, strict=True):
        mean = charmax[at:at + n].mean(axis=0)
        at += n
        best = int(mean.argmax())
        g.near_tag_id = tags[best]
        g.near_score = round(float(mean[best]), 4)


def _count_name_votes(session: Session, groups: list[Group]) -> None:
    """Each group's tagger name votes: on how many of its pictures each
    character name was guessed, by the tagger sure enough to suggest it."""
    from .name_guesses import sure_character_names

    names = sure_character_names(session, [p for g in groups for p in g.image_ids])
    for g in groups:
        votes: Counter = Counter()
        for p in g.image_ids:
            votes.update(names.get(p, ()))
        g.name_votes = [
            {"name": n, "pictures": c}
            for n, c in sorted(votes.items(), key=lambda x: (-x[1], x[0]))[:NAME_VOTES_KEPT]
        ]


def _overlaps(group_ids: list[int], member_of: dict[int, list[int]]) -> Counter:
    hits: Counter = Counter()
    for p in group_ids:
        for pid in member_of.get(p, ()):
            hits[pid] += 1
    return hits


def reconcile(session: Session, groups: list[Group], *, min_pictures: int = MIN_PICTURES) -> dict:
    """Write `groups` as the pending proposals. Does not commit.

    A group that is mostly the pictures of a named or dismissed proposal is
    dropped. A group that is mostly the pictures of a pending one takes over
    its row, keeping the name the operator gave it, less the pictures they
    removed from it; the rest are new rows. A pending row no group matched is
    deleted, or closed as named when the operator named part of it. A decided
    proposal none of whose pictures exist any more is pruned."""
    existing = session.execute(select(CharacterProposal)).scalars().all()
    by_id = {p.id: p for p in existing}
    member_of: dict[int, list[int]] = defaultdict(list)
    for p in existing:
        for i in p.image_ids:
            member_of[i].append(p.id)
    excluded: dict[int, set[int]] = defaultdict(set)
    for pid, iid in session.execute(
        select(CharacterProposalExclusion.proposal_id, CharacterProposalExclusion.image_record_id)
    ):
        excluded[pid].add(iid)

    def same(group_n: int, prop: CharacterProposal, hits: int) -> bool:
        return hits >= SAME_GROUP * min(group_n, len(prop.image_ids))

    kept_pending: set[int] = set()
    out = {"groups": len(groups), "new": 0, "kept": 0, "suppressed": 0, "removed": 0, "pruned": 0}
    for g in groups:
        hits = _overlaps(g.image_ids, member_of)
        if any(
            by_id[pid].status != PENDING and same(len(g.image_ids), by_id[pid], n)
            for pid, n in hits.items()
        ):
            out["suppressed"] += 1
            continue
        match = next((
            by_id[pid] for pid, n in hits.most_common()
            if by_id[pid].status == PENDING and pid not in kept_pending
            and same(len(g.image_ids), by_id[pid], n)
        ), None)
        drop = excluded.get(match.id, set()) if match else set()
        pairs = [(i, r) for i, r in zip(g.image_ids, g.region_ids, strict=True) if i not in drop]
        if len(pairs) < min_pictures:
            continue
        values = {
            "image_ids": [i for i, _ in pairs], "region_ids": [r for _, r in pairs],
            "n_pictures": len(pairs), "n_artists": g.n_artists, "cohesion": g.cohesion,
            "near_tag_id": g.near_tag_id, "near_score": g.near_score,
            "name_votes": g.name_votes,
        }
        if match is not None:
            for k, v in values.items():
                setattr(match, k, v)
            kept_pending.add(match.id)
            out["kept"] += 1
        else:
            session.add(CharacterProposal(status=PENDING, **values))
            out["new"] += 1

    # An open group no new group matched goes, unless the operator has
    # already named part of it: that one is closed as named.
    unmatched = [p for p in existing if p.status == PENDING and p.id not in kept_pending]
    for p in unmatched:
        if p.tag_id is not None:
            p.status = NAMED
    stale = [p.id for p in unmatched if p.tag_id is None]
    if stale:
        session.execute(delete(CharacterProposal).where(CharacterProposal.id.in_(stale)))
    out["removed"] = len(stale)

    decided = [p for p in existing if p.status != PENDING]
    wanted = {i for p in decided for i in p.image_ids}
    alive: set[int] = set()
    ids = list(wanted)
    for start in range(0, len(ids), _IN_CHUNK):
        alive.update(session.execute(
            select(ImageRecord.id).where(ImageRecord.id.in_(ids[start:start + _IN_CHUNK]))
        ).scalars())
    gone = [p.id for p in decided if not alive.intersection(p.image_ids)]
    if gone:
        session.execute(delete(CharacterProposal).where(CharacterProposal.id.in_(gone)))
    out["pruned"] = len(gone)
    session.flush()
    return out


def _signature(session: Session) -> str:
    """The figures in scope, the newest of them, and the newest tagger
    guess: tagging or importing a picture changes it, and so does a guess
    that could add a name vote."""
    from .name_guesses import newest_guess_id

    q = _scope().subquery()
    n, newest = session.execute(select(func.count(), func.max(q.c.id))).one()
    return f"{n}:{newest or 0}:{newest_guess_id(session)}"


def rebuild_proposals(session: Session, *, full: bool = False) -> dict:
    """Recompute the look-alike groups and replace the pending proposals.

    Skipped when another rebuild holds the lock, and when the figures in
    scope are what the last rebuild used unless `full`. Every group is computed before the first write, and the writes
    commit together, so a run stopped part-way leaves the previous proposals
    in place. Returns counts for the run."""
    import numpy as np

    if not session.execute(select(func.pg_try_advisory_xact_lock(_REBUILD_LOCK))).scalar():
        return {"skipped": "running"}
    settings = MLSettings.load_sync(session)
    sig = _signature(session)
    if not full and settings.character_groups_signature == sig:
        return {"skipped": True}
    rid, iid, X, post_of, artist_of = _load(session, np)
    groups = build_groups(rid.tolist(), iid.tolist(), X, post_of, artist_of, np)
    _mark_near_characters(session, groups, iid, X, np)
    _count_name_votes(session, groups)
    out = reconcile(session, groups)
    out.update(figures=int(len(rid)), pictures=len(post_of))
    settings.character_groups_signature = sig
    session.commit()
    return out
