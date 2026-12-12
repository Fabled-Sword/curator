"""The smaller-copies cleanup: the scan that pairs each smaller copy in a copy
group with the group's largest picture, the merge that gives the larger copy
the smaller one's place, and the review routes.

Post-DML state is read with column selects (reference-async-coredml-test-assertions).
"""

from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

import backend.app.tasks.library_audit  # noqa: F401 — celery registration
from backend.app.models import (
    Artist,
    Collection,
    ImageProvenance,
    ImageRecord,
    ImageVariant,
    LibraryAuditRun,
    Post,
    ReleasePost,
    ReleasePostImage,
    SmallerCopyPair,
    Tag,
    TagKind,
    collection_image,
)
from backend.app.models.series_page import SeriesPage
from backend.app.models.tag import image_tag
from backend.app.services import smaller_copies
from backend.app.services.smaller_copies import Member, pairs_in_group
from tests.doubles import comic_page

pytestmark = pytest.mark.integration


def _record(db_sync, path: Path, im: Image.Image, *, mime="image/png") -> ImageRecord:
    im.save(path)
    rec = ImageRecord(
        path=str(path),
        sha256=f"smaller-{path.name}".ljust(64, "x")[:64],
        size_bytes=path.stat().st_size,
        mime=mime,
        width=im.width, height=im.height,
        origin="imported_filesystem",
        integrity_status="ok",
    )
    db_sync.add(rec)
    db_sync.flush()
    return rec


def _group(db_sync, lead: ImageRecord, *others: ImageRecord) -> None:
    for o in others:
        db_sync.add(ImageVariant(image_id=o.id, lead_id=lead.id))
    db_sync.flush()


def _member(rec: ImageRecord) -> Member:
    return Member(rec.id, rec.path, rec.width, rec.height, rec.size_bytes, rec.mime)


# --- Which members are smaller copies ----------------------------------------

def test_a_rescale_is_a_smaller_copy_and_a_translation_is_not(db_sync, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    big = _record(db_sync, tmp_path / "big.png", english)
    small = _record(db_sync, tmp_path / "small.png", english.resize((600, 850), Image.LANCZOS))
    german = _record(
        db_sync, tmp_path / "de.png",
        comic_page("WOHIN GEHST\nDU DENN?").resize((600, 850), Image.LANCZOS),
    )
    pairs = pairs_in_group([_member(big), _member(small), _member(german)])
    assert [(p.copy_id, p.keeper_id) for p in pairs] == [(small.id, big.id)]


def test_a_copy_of_the_keepers_own_size_is_not_offered(db_sync, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    a = _record(db_sync, tmp_path / "a.png", english)
    b = _record(db_sync, tmp_path / "b.jpg", english, mime="image/jpeg")
    assert pairs_in_group([_member(a), _member(b)]) == []


def test_an_animation_is_left_out(db_sync, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    big = _record(db_sync, tmp_path / "big.gif", english, mime="image/gif")
    small = _record(db_sync, tmp_path / "small.png", english.resize((600, 850)))
    assert pairs_in_group([_member(big), _member(small)]) == []


# --- The scan -------------------------------------------------------------------

def _audit(db_sync, status="running") -> int:
    audit = LibraryAuditRun(rule="smaller_copies", params={}, status=status, matched_ids=[])
    db_sync.add(audit)
    db_sync.commit()
    return audit.id


def test_the_scan_records_each_pair_and_finishes_ready(db_sync, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    big = _record(db_sync, tmp_path / "big.png", english)
    small = _record(db_sync, tmp_path / "small.png", english.resize((600, 850), Image.LANCZOS))
    german = _record(
        db_sync, tmp_path / "de.png",
        comic_page("WOHIN GEHST\nDU DENN?").resize((600, 850), Image.LANCZOS),
    )
    # The group's lead is the smaller copy: the keeper is chosen by size, not lead.
    _group(db_sync, small, big, german)
    audit_id = _audit(db_sync)

    from backend.app.tasks.library_audit import scan_smaller_copies
    scan_smaller_copies.run(audit_id)

    pairs = db_sync.execute(
        select(SmallerCopyPair.copy_id, SmallerCopyPair.keeper_id, SmallerCopyPair.keep)
        .where(SmallerCopyPair.audit_id == audit_id)
    ).all()
    assert [tuple(p) for p in pairs] == [(small.id, big.id, False)]
    status, scanned, matched = db_sync.execute(
        select(LibraryAuditRun.status, LibraryAuditRun.scanned_count, LibraryAuditRun.matched_count)
        .where(LibraryAuditRun.id == audit_id)
    ).one()
    assert (status, scanned, matched) == ("ready", 1, 1)


def test_the_scan_time_boxes_and_resumes(db_sync, tmp_path, monkeypatch):
    english = comic_page("WHERE ARE\nYOU GOING?")
    big = _record(db_sync, tmp_path / "big.png", english)
    small = _record(db_sync, tmp_path / "small.png", english.resize((600, 850), Image.LANCZOS))
    _group(db_sync, big, small)
    audit_id = _audit(db_sync)

    from backend.app.tasks import library_audit as la
    delays = []
    monkeypatch.setattr(la.scan_smaller_copies, "delay", lambda aid: delays.append(aid))
    monkeypatch.setattr(la, "_CHUNK_SECONDS", 0)
    la.scan_smaller_copies.run(audit_id)

    assert delays == [audit_id]
    status = db_sync.execute(
        select(LibraryAuditRun.status).where(LibraryAuditRun.id == audit_id)
    ).scalar_one()
    assert status == "running"


# --- The merge ------------------------------------------------------------------

def _pair_on_disk(db_sync, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    keeper = _record(db_sync, tmp_path / "big.png", english)
    copy = _record(db_sync, tmp_path / "small.png", english.resize((600, 850), Image.LANCZOS))
    return keeper, copy


def test_the_keeper_takes_the_copys_place_before_the_copy_is_deleted(db_sync, tmp_path):
    keeper, copy = _pair_on_disk(db_sync, tmp_path)
    artist = Artist(name="Merge Artist", slug="merge-artist")
    db_sync.add(artist)
    db_sync.flush()
    post = Post(artist_id=artist.id, external_post_id="merge-post")
    series = Tag(name="Merge Series", kind=TagKind.series)
    tag = Tag(name="merge-tag", kind=TagKind.general)
    shelf = Collection(name="Shelf", slug="merge-shelf")
    release = ReleasePost(title="Release")
    db_sync.add_all([post, series, tag, shelf, release])
    db_sync.flush()
    db_sync.add(ImageProvenance(image_record_id=copy.id, post_id=post.id))
    db_sync.add(SeriesPage(series_tag_id=series.id, image_id=copy.id, page_number=3))
    db_sync.add(ReleasePostImage(release_post_id=release.id, image_id=copy.id, position=0))
    db_sync.execute(image_tag.insert().values(image_record_id=copy.id, tag_id=tag.id))
    db_sync.execute(collection_image.insert().values(
        collection_id=shelf.id, image_record_id=copy.id,
    ))
    release.cover_image_id = copy.id
    copy.kept_from_viewers = True
    copy.primary_post_id = post.id
    audit_id = _audit(db_sync, status="applying")
    db_sync.add(SmallerCopyPair(audit_id=audit_id, copy_id=copy.id, keeper_id=keeper.id, detail=2.0))
    db_sync.commit()
    k, c = keeper.id, copy.id
    post_id, series_id, tag_id = post.id, series.id, tag.id
    shelf_id, release_id = shelf.id, release.id

    counts, _, done = smaller_copies.apply_pairs(
        db_sync, audit_id=audit_id, content_root=tmp_path, after=0,
    )

    assert done and counts["merged"] == 1 and counts["skipped"] == 0
    assert db_sync.execute(select(ImageRecord.id).where(ImageRecord.id == c)).first() is None
    assert not (tmp_path / "small.png").exists()
    assert db_sync.execute(
        select(ImageProvenance.post_id).where(ImageProvenance.image_record_id == k)
    ).scalars().all() == [post_id]
    assert db_sync.execute(
        select(SeriesPage.series_tag_id, SeriesPage.page_number).where(SeriesPage.image_id == k)
    ).one() == (series_id, 3)
    assert db_sync.execute(
        select(ReleasePostImage.release_post_id).where(ReleasePostImage.image_id == k)
    ).scalar_one() == release_id
    assert db_sync.execute(
        select(image_tag.c.tag_id).where(image_tag.c.image_record_id == k)
    ).scalars().all() == [tag_id]
    assert db_sync.execute(
        select(collection_image.c.collection_id).where(collection_image.c.image_record_id == k)
    ).scalars().all() == [shelf_id]
    assert db_sync.execute(
        select(ReleasePost.cover_image_id).where(ReleasePost.id == release_id)
    ).scalar_one() == k
    assert db_sync.execute(
        select(ImageRecord.kept_from_viewers, ImageRecord.primary_post_id).where(ImageRecord.id == k)
    ).one() == (True, post_id)


def test_a_post_both_copies_sit_in_keeps_one_link(db_sync, tmp_path):
    keeper, copy = _pair_on_disk(db_sync, tmp_path)
    artist = Artist(name="Both Artist", slug="both-artist")
    db_sync.add(artist)
    db_sync.flush()
    post = Post(artist_id=artist.id, external_post_id="both-post")
    db_sync.add(post)
    db_sync.flush()
    db_sync.add_all([
        ImageProvenance(image_record_id=keeper.id, post_id=post.id),
        ImageProvenance(image_record_id=copy.id, post_id=post.id),
    ])
    audit_id = _audit(db_sync, status="applying")
    db_sync.add(SmallerCopyPair(audit_id=audit_id, copy_id=copy.id, keeper_id=keeper.id, detail=2.0))
    db_sync.commit()
    post_id, keeper_id = post.id, keeper.id

    smaller_copies.apply_pairs(db_sync, audit_id=audit_id, content_root=tmp_path, after=0)

    assert db_sync.execute(
        select(ImageProvenance.image_record_id).where(ImageProvenance.post_id == post_id)
    ).scalars().all() == [keeper_id]


def test_a_kept_pair_and_a_pair_whose_file_is_gone_are_left_alone(db_sync, tmp_path):
    keeper, copy = _pair_on_disk(db_sync, tmp_path)
    english = comic_page("WHERE ARE\nYOU GOING?")
    gone = _record(db_sync, tmp_path / "gone.png", english.resize((500, 708), Image.LANCZOS))
    (tmp_path / "gone.png").unlink()
    audit_id = _audit(db_sync, status="applying")
    db_sync.add_all([
        SmallerCopyPair(audit_id=audit_id, copy_id=copy.id, keeper_id=keeper.id,
                        detail=2.0, keep=True),
        SmallerCopyPair(audit_id=audit_id, copy_id=gone.id, keeper_id=keeper.id, detail=2.0),
    ])
    db_sync.commit()

    counts, _, done = smaller_copies.apply_pairs(
        db_sync, audit_id=audit_id, content_root=tmp_path, after=0,
    )

    assert done and counts == {"merged": 0, "skipped": 1, "freed_bytes": 0}
    left = db_sync.execute(
        select(ImageRecord.id).where(ImageRecord.id.in_((copy.id, gone.id)))
    ).scalars().all()
    assert sorted(left) == sorted((copy.id, gone.id))


def test_applying_marks_the_run_applied_with_its_totals(db_sync, tmp_path, monkeypatch):
    keeper, copy = _pair_on_disk(db_sync, tmp_path)
    size = copy.size_bytes
    audit_id = _audit(db_sync, status="applying")
    db_sync.add(SmallerCopyPair(audit_id=audit_id, copy_id=copy.id, keeper_id=keeper.id, detail=2.0))
    db_sync.commit()

    from backend.app.tasks import admin
    from backend.app.tasks import library_audit as la
    folds = []
    monkeypatch.setattr(admin.fold_variants_task, "delay", lambda: folds.append(1))
    monkeypatch.setattr(la, "CONTENT_ROOT", tmp_path)
    la.apply_smaller_copies.run(audit_id)

    status, params = db_sync.execute(
        select(LibraryAuditRun.status, LibraryAuditRun.params).where(LibraryAuditRun.id == audit_id)
    ).one()
    assert status == "applied"
    assert params["result"] == {"merged": 1, "skipped": 0, "freed_bytes": size}
    assert folds == [1]


def test_confirming_a_run_queues_the_merge_and_holds_off_another_scan(db_sync, monkeypatch):
    from backend.app.services import cleanup_service
    from backend.app.tasks import library_audit as la
    queued = []
    monkeypatch.setattr(la.apply_smaller_copies, "delay", lambda aid: queued.append(aid))
    audit_id = _audit(db_sync, status="ready")

    cleanup_service.apply_audit_run(
        db_sync, audit_id=audit_id, confirm_token=f"delete-audit-{audit_id}",
        content_root=Path("/nonexistent"),
    )

    assert queued == [audit_id]
    assert db_sync.execute(
        select(LibraryAuditRun.status).where(LibraryAuditRun.id == audit_id)
    ).scalar_one() == "applying"
    with pytest.raises(cleanup_service.AuditAlreadyRunning):
        cleanup_service.start_audit_run(db_sync, rule="smaller_copies", params={})


# --- The review routes ------------------------------------------------------------

@pytest.mark.asyncio
async def test_pairs_are_listed_and_a_pair_can_be_kept(client, db, tmp_path):
    english = comic_page("WHERE ARE\nYOU GOING?")
    recs = []
    for name, im in (("big.png", english),
                     ("small.png", english.resize((600, 850), Image.LANCZOS))):
        im.save(tmp_path / name)
        rec = ImageRecord(
            path=str(tmp_path / name), sha256=f"review-{name}".ljust(64, "x")[:64],
            size_bytes=(tmp_path / name).stat().st_size, mime="image/png",
            width=im.width, height=im.height, origin="imported_filesystem",
            integrity_status="ok",
        )
        db.add(rec)
        recs.append(rec)
    audit = LibraryAuditRun(rule="smaller_copies", params={}, status="ready", matched_ids=[])
    db.add(audit)
    await db.flush()
    keeper, copy = recs
    audit_id, copy_id, keeper_id, copy_size = audit.id, copy.id, keeper.id, copy.size_bytes
    db.add(SmallerCopyPair(audit_id=audit_id, copy_id=copy_id, keeper_id=keeper_id, detail=4.5))
    await db.commit()

    resp = await client.get(f"/api/cleanup/audit/{audit_id}/pairs")
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body["counts"] == {"to_merge": 1, "bytes": copy_size, "kept": 0}
    [pair] = body["pairs"]
    assert (pair["copy"]["id"], pair["keeper"]["id"], pair["detail"], pair["keep"]) == (
        copy_id, keeper_id, 4.5, False,
    )
    assert (pair["copy"]["width"], pair["keeper"]["width"]) == (600, 1200)

    resp = await client.post(
        f"/api/cleanup/audit/{audit_id}/pairs/keep", json={"keep": True, "copy_ids": [copy_id]},
    )
    assert resp.status_code == 200
    body = await resp.get_json()
    assert body["changed"] == 1
    assert body["counts"] == {"to_merge": 0, "bytes": 0, "kept": 1}
