"""Look-alike groups: untagged figures that look like one character form a
group, two characters stay apart, a loose chain splits at its weak link, a
repost or a single post never makes a group, and a rebuild keeps what the
operator decided."""

import numpy as np
import pytest
from sqlalchemy import select

from backend.app.models import (
    Artist,
    CharacterProposal,
    CharacterProposalExclusion,
    ImageRegion,
    ImageVariant,
    NameGuess,
    Post,
    Tag,
    TagKind,
)
from backend.app.models.tag import image_tag
from backend.app.services.ml.character_groups import (
    build_groups,
    rebuild_proposals,
    split_groups,
)
from tests.factories import make_image

DIM = 768
_rng = np.random.default_rng(1539)


def _base() -> np.ndarray:
    v = _rng.standard_normal(DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def _like(base: np.ndarray, sim: float = 0.97) -> np.ndarray:
    """A unit vector at cosine `sim` to `base`."""
    u = _rng.standard_normal(DIM).astype(np.float32)
    u -= u.dot(base) * base
    u /= np.linalg.norm(u)
    return (sim * base + np.sqrt(1 - sim * sim) * u).astype(np.float32)


def _figures(pictures):
    """[(picture id, [vectors])] -> region ids, picture ids, X, one post per
    picture, one artist."""
    rid, iid, rows = [], [], []
    for pid, vecs in pictures:
        for v in vecs:
            rid.append(1000 + len(rid))
            iid.append(pid)
            rows.append(v)
    X = np.vstack(rows)
    X /= np.linalg.norm(X, axis=1, keepdims=True)
    post_of = {p: 500 + p for p, _ in pictures}
    artist_of = {p: 1 for p, _ in pictures}
    return rid, iid, X, post_of, artist_of


def _members(groups):
    return sorted(sorted(g.image_ids) for g in groups)


def test_two_characters_stay_apart():
    a, b = _base(), _base()
    pics = [(i, [_like(a)]) for i in range(1, 7)] + [(i, [_like(b)]) for i in range(11, 17)]
    groups = build_groups(*_figures(pics), np)
    assert _members(groups) == [[1, 2, 3, 4, 5, 6], [11, 12, 13, 14, 15, 16]]
    assert all(g.n_posts == 6 and g.n_artists == 1 for g in groups)


def test_a_picture_of_both_characters_sits_in_both_groups_without_joining_them():
    a, b = _base(), _base()
    pics = ([(i, [_like(a)]) for i in range(1, 6)]
            + [(i, [_like(b)]) for i in range(11, 16)]
            + [(99, [_like(a), _like(b)])])
    groups = build_groups(*_figures(pics), np)
    assert _members(groups) == [[1, 2, 3, 4, 5, 99], [11, 12, 13, 14, 15, 99]]


def test_a_loose_chain_splits_at_its_weak_link():
    a, b = _base(), _base()
    X = np.vstack([_like(a, 0.99) for _ in range(5)] + [_like(b, 0.99) for _ in range(5)])
    owner = np.arange(10)
    pairs = [(i, j, 0.97) for i in range(5) for j in range(i + 1, 5)]
    pairs += [(i, j, 0.97) for i in range(5, 10) for j in range(i + 1, 10)]
    pairs.append((4, 5, 0.89))
    ea, eb, es = (np.array(c) for c in zip(*pairs, strict=True))
    groups = split_groups(ea, eb, es.astype(np.float32), X, owner, np)
    assert sorted(sorted(f) for f, _e, _c in groups) == [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9]]


def test_a_group_needs_five_pictures_from_two_posts():
    a = _base()
    rid, iid, X, post_of, artist_of = _figures([(i, [_like(a)]) for i in range(1, 7)])
    assert build_groups(rid[:4], iid[:4], X[:4], post_of, artist_of, np) == []
    one_post = dict.fromkeys(post_of, 500)
    assert build_groups(rid, iid, X, one_post, artist_of, np) == []


# ── The rebuild, on the database ──────────────────────────────────────────────

integration = pytest.mark.integration


def _seed_artist(db):
    artist = Artist(name="Group Artist", slug="group-artist")
    db.add(artist)
    db.flush()
    return artist


def _picture(db, artist, n: int, vec) -> int:
    post = Post(artist_id=artist.id, external_post_id=f"grp{n}", post_title=f"Grp {n}")
    db.add(post)
    db.flush()
    img = make_image(db, f"{n:064d}", primary_post_id=post.id, artist_id=artist.id)
    db.add(ImageRegion(
        image_record_id=img.id, kind="figure", rx=0.0, ry=0.0, rw=1.0, rh=1.0,
        ccip_embedding=vec.tolist(), embedding_version="ccip-test",
    ))
    db.flush()
    return img.id


def _proposals(db):
    return db.execute(select(CharacterProposal).order_by(CharacterProposal.id)).scalars().all()


@integration
def test_a_rebuild_proposes_the_group_with_its_tagger_votes(db_sync):
    artist = _seed_artist(db_sync)
    a = _base()
    ids = [_picture(db_sync, artist, n, _like(a)) for n in range(1, 7)]
    for iid in ids[:4]:
        db_sync.add(NameGuess(image_record_id=iid, model="wd-eva02-large-v3",
                              name="princess_bubblegum", category="character", score=0.8))
    db_sync.add(NameGuess(image_record_id=ids[4], model="wd-eva02-large-v3",
                          name="marceline", category="character", score=0.3))
    db_sync.flush()

    out = rebuild_proposals(db_sync)
    assert out["new"] == 1
    [prop] = _proposals(db_sync)
    assert sorted(prop.image_ids) == sorted(ids)
    assert prop.status == "pending" and prop.n_pictures == 6
    assert prop.name_votes == [{"name": "princess_bubblegum", "pictures": 4}]


@integration
def test_a_dismissed_group_is_not_proposed_again_and_a_pending_one_keeps_its_id(db_sync):
    artist = _seed_artist(db_sync)
    a, b = _base(), _base()
    a_ids = [_picture(db_sync, artist, n, _like(a)) for n in range(1, 7)]
    b_ids = [_picture(db_sync, artist, n, _like(b)) for n in range(11, 18)]
    rebuild_proposals(db_sync)
    props = {len(p.image_ids): p for p in _proposals(db_sync)}
    dismissed, pending = props[6], props[7]
    dismissed.status = "dismissed"
    db_sync.add(CharacterProposalExclusion(proposal_id=pending.id, image_record_id=b_ids[0]))
    db_sync.commit()

    out = rebuild_proposals(db_sync, full=True)
    assert out["suppressed"] == 1 and out["kept"] == 1 and out["new"] == 0
    rows = {p.id: p for p in _proposals(db_sync)}
    assert set(rows) == {dismissed.id, pending.id}
    assert rows[dismissed.id].status == "dismissed"
    assert sorted(rows[dismissed.id].image_ids) == sorted(a_ids)
    assert sorted(rows[pending.id].image_ids) == sorted(b_ids[1:])


@integration
def test_a_repost_or_a_tagged_picture_is_not_grouped(db_sync):
    artist = _seed_artist(db_sync)
    a = _base()
    ids = [_picture(db_sync, artist, n, _like(a)) for n in range(1, 6)]
    # One of the five is a repost of another and one carries a character,
    # which leaves three: too few for a group until two more arrive.
    db_sync.add(ImageVariant(image_id=ids[1], lead_id=ids[0]))
    char = Tag(name="Someone", kind=TagKind.character)
    db_sync.add(char)
    db_sync.flush()
    db_sync.execute(image_tag.insert().values(
        image_record_id=ids[2], tag_id=char.id, source="manual",
    ))
    db_sync.flush()
    assert rebuild_proposals(db_sync)["groups"] == 0
    more = [_picture(db_sync, artist, n, _like(a)) for n in (8, 9)]
    rebuild_proposals(db_sync)
    [prop] = _proposals(db_sync)
    assert sorted(prop.image_ids) == sorted([ids[0], ids[3], ids[4], *more])


@integration
def test_a_rebuild_is_skipped_until_a_figure_or_a_guess_is_new(db_sync):
    artist = _seed_artist(db_sync)
    a = _base()
    ids = [_picture(db_sync, artist, n, _like(a)) for n in range(1, 7)]
    assert rebuild_proposals(db_sync)["new"] == 1
    assert rebuild_proposals(db_sync) == {"skipped": True}
    db_sync.add(NameGuess(image_record_id=ids[0], model="wd-eva02-large-v3",
                          name="finn", category="character", score=0.9))
    db_sync.flush()
    out = rebuild_proposals(db_sync)
    assert out["kept"] == 1
    assert _proposals(db_sync)[0].name_votes == [{"name": "finn", "pictures": 1}]
    _picture(db_sync, artist, 7, _like(a))
    out = rebuild_proposals(db_sync)
    assert out["kept"] == 1 and out["new"] == 0
    [prop] = _proposals(db_sync)
    assert prop.n_pictures == 7


@integration
def test_a_rebuild_while_another_is_running_is_skipped(db_sync, sync_engine):
    from sqlalchemy import func

    from backend.app.services.ml.character_groups import _REBUILD_LOCK

    with sync_engine.connect() as other:
        other.execute(select(func.pg_advisory_lock(_REBUILD_LOCK)))
        try:
            assert rebuild_proposals(db_sync) == {"skipped": "running"}
        finally:
            other.execute(select(func.pg_advisory_unlock(_REBUILD_LOCK)))


@integration
def test_a_partly_named_group_that_no_longer_forms_is_closed_as_named(db_sync):
    artist = _seed_artist(db_sync)
    a = _base()
    ids = [_picture(db_sync, artist, n, _like(a)) for n in range(1, 7)]
    rebuild_proposals(db_sync)
    [prop] = _proposals(db_sync)
    char = Tag(name="Ember", kind=TagKind.character)
    db_sync.add(char)
    db_sync.flush()
    # Four named, which leaves two untagged: too few for a group.
    for iid in ids[:4]:
        db_sync.execute(image_tag.insert().values(
            image_record_id=iid, tag_id=char.id, source="ml_accepted",
        ))
    prop.tag_id = char.id
    prop.image_ids, prop.region_ids = prop.image_ids[4:], prop.region_ids[4:]
    db_sync.commit()

    out = rebuild_proposals(db_sync, full=True)
    assert out["groups"] == 0 and out["removed"] == 0
    [prop] = _proposals(db_sync)
    assert prop.status == "named" and prop.tag_id == char.id
