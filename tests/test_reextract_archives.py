"""Re-extract archive PostAttachments that were filed opaquely
(magic-byte gate missed them) and link their members to the post."""

import hashlib
import io
import zipfile

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    Post,
    PostAttachment,
    Source,
)
from backend.app.services import cleanup_service

pytestmark = pytest.mark.integration


def _jpeg(color, size=256):
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "JPEG")
    return buf.getvalue()


def _patterned_jpeg(idx, size=256):
    """Structurally distinct per idx so the members don't phash-collapse — solid
    colors collide to distance 0 and the second would dedupe away (the two-axis
    dedup gotcha). A rectangle at an idx-derived position keeps phashes apart."""
    img = Image.new("RGB", (size, size), "white")
    x = 20 + idx * 60
    ImageDraw.Draw(img).rectangle([x, x, x + 70, x + 70], fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def test_reextract_links_archive_members_to_post(db_sync, tmp_path, monkeypatch):
    from backend.app.tasks import ml as ml_mod
    from backend.app.tasks import thumbnail as thumb_mod

    # No broker in this path — the post-import enqueue is best-effort anyway.
    monkeypatch.setattr(thumb_mod.generate_thumbnail, "delay", lambda *a, **k: None)
    monkeypatch.setattr(ml_mod.embed_image, "delay", lambda *a, **k: None)

    content_root = tmp_path / "images"
    content_root.mkdir()

    artist = Artist(name="Bob", slug="bob")
    db_sync.add(artist)
    db_sync.flush()
    source = Source(
        artist_id=artist.id, platform="patreon",
        url="https://patreon.com/bob",
    )
    db_sync.add(source)
    db_sync.flush()
    saved = {"id": "59102952", "title": "December pack", "tags": ["wip"]}
    post = Post(
        source_id=source.id, artist_id=artist.id, external_post_id="59102952",
        post_url="https://www.patreon.com/posts/59102952",
        post_title="December pack", raw_metadata=saved,
    )
    db_sync.add(post)
    db_sync.flush()

    # A real zip stored under a mangled / extension-less name (the failure case).
    store_dir = content_root / "attachments" / "abc"
    store_dir.mkdir(parents=True)
    arc = store_dir / "01_https___www.patreon.com_media-u_v3_59102952"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("inside.jpg", _jpeg("red"))
    sha = hashlib.sha256(arc.read_bytes()).hexdigest()
    att = PostAttachment(
        post_id=post.id, artist_id=artist.id, sha256=sha, path=str(arc),
        original_filename=arc.name, ext="", size_bytes=arc.stat().st_size,
    )
    db_sync.add(att)
    db_sync.flush()
    att_id = att.id
    db_sync.commit()

    summary = cleanup_service.reextract_archive_attachments(
        db_sync, content_root=content_root,
    )
    assert summary["archives"] == 1
    assert summary["members_imported"] == 1
    assert summary["posts_touched"] == 1

    images = db_sync.execute(select(ImageRecord)).scalars().all()
    assert len(images) == 1
    prov = db_sync.execute(
        select(ImageProvenance).where(ImageProvenance.post_id == post.id)
    ).scalars().all()
    assert len(prov) == 1
    assert prov[0].image_record_id == images[0].id
    # re-extraction stamps which archive the member came from —
    # this is the backfill path for pre-existing opaque archives.
    assert prov[0].from_attachment_id == att_id
    # The post keeps its own fields; the sidecar staged for the import only
    # names it.
    db_sync.refresh(post)
    assert post.raw_metadata == saved
    assert post.post_title == "December pack"

    # Idempotent — a second run imports nothing new (member dedups by sha256).
    again = cleanup_service.reextract_archive_attachments(
        db_sync, content_root=content_root,
    )
    assert again["members_imported"] == 0
    assert db_sync.execute(select(ImageRecord)).scalars().all() == images


def test_reextract_timebox_resumes_from_cursor(db_sync, tmp_path, monkeypatch):
    """A 0-second budget cuts the chunk after the first attachment and reports a
    resume cursor; the next run starts strictly after it and finishes the rest."""
    from backend.app.tasks import ml as ml_mod
    from backend.app.tasks import thumbnail as thumb_mod

    monkeypatch.setattr(thumb_mod.generate_thumbnail, "delay", lambda *a, **k: None)
    monkeypatch.setattr(ml_mod.embed_image, "delay", lambda *a, **k: None)

    content_root = tmp_path / "images"
    content_root.mkdir()

    artist = Artist(name="Bob", slug="bob")
    db_sync.add(artist)
    db_sync.flush()
    source = Source(
        artist_id=artist.id, platform="patreon",
        url="https://patreon.com/bob",
    )
    db_sync.add(source)
    db_sync.flush()
    post = Post(
        source_id=source.id, artist_id=artist.id, external_post_id="42",
        post_url="https://www.patreon.com/posts/42",
    )
    db_sync.add(post)
    db_sync.flush()

    store_dir = content_root / "attachments" / "two"
    store_dir.mkdir(parents=True)
    att_ids = []
    for n in range(2):
        arc = store_dir / f"{n}_archive"
        with zipfile.ZipFile(arc, "w") as zf:
            zf.writestr(f"member{n}.jpg", _patterned_jpeg(n))
        sha = hashlib.sha256(arc.read_bytes()).hexdigest()
        att = PostAttachment(
            post_id=post.id, artist_id=artist.id, sha256=sha, path=str(arc),
            original_filename=arc.name, ext="", size_bytes=arc.stat().st_size,
        )
        db_sync.add(att)
        db_sync.flush()
        att_ids.append(att.id)
    db_sync.commit()

    # Budget 0 → break right after the first attachment commits.
    first = cleanup_service.reextract_archive_attachments(
        db_sync, content_root=content_root, time_budget_seconds=0.0,
    )
    assert first["partial"] is True
    assert first["scanned"] == 1
    assert first["members_imported"] == 1
    assert first["resume_after_id"] == att_ids[0]

    # Resume strictly after the cursor — picks up the second, then runs dry.
    second = cleanup_service.reextract_archive_attachments(
        db_sync, content_root=content_root, after_id=att_ids[0],
    )
    assert second["partial"] is False
    assert second["scanned"] == 1
    assert second["members_imported"] == 1
    assert len(db_sync.execute(select(ImageRecord)).scalars().all()) == 2


def test_reextract_reaches_archives_without_a_post_and_passes_over_extracted_ones(
    db_sync, tmp_path, monkeypatch,
):
    from backend.app.tasks import ml as ml_mod
    from backend.app.tasks import thumbnail as thumb_mod

    monkeypatch.setattr(thumb_mod.generate_thumbnail, "delay", lambda *a, **k: None)
    monkeypatch.setattr(ml_mod.embed_image, "delay", lambda *a, **k: None)

    content_root = tmp_path / "images"
    store_dir = content_root / "attachments" / "def"
    store_dir.mkdir(parents=True)
    artist = Artist(name="Cleo", slug="cleo")
    db_sync.add(artist)
    db_sync.flush()

    # A filesystem-imported archive: an artist, no post, no sidecar.
    arc = store_dir / "20210630_Demons.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("1.jpg", _patterned_jpeg(0))
        zf.writestr("2.jpg", _patterned_jpeg(1))
    att = PostAttachment(
        post_id=None, artist_id=artist.id,
        sha256=hashlib.sha256(arc.read_bytes()).hexdigest(), path=str(arc),
        original_filename=arc.name, ext=".zip", size_bytes=arc.stat().st_size,
    )
    db_sync.add(att)
    db_sync.commit()

    summary = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert summary["without_post"] == 1
    assert summary["members_imported"] == 2
    images = db_sync.execute(select(ImageRecord)).scalars().all()
    assert {i.artist_id for i in images} == {artist.id}
    # The members sit in a folder named after the archive, and the stored
    # archive itself is untouched.
    assert all("/cleo/20210630_Demons/" in i.path for i in images)
    assert arc.is_file()
    assert not list((content_root / "cleo" / "20210630_Demons").glob("archive.*"))


def test_an_archive_on_a_post_with_no_source_stays_on_that_post(
    db_sync, tmp_path, monkeypatch,
):
    """A post can outlive its source (the subscription removed, or kept from the
    legacy library). Its archive's members go to that post, even when the artist
    has another source on the same platform, and no second post is filed under
    that source."""
    _no_broker(monkeypatch)
    content_root = tmp_path / "images"
    store_dir = content_root / "attachments" / "ccc"
    store_dir.mkdir(parents=True)
    artist = Artist(name="Yara", slug="yara")
    db_sync.add(artist)
    db_sync.flush()
    db_sync.add(Source(artist_id=artist.id, platform="discord",
                       url="https://discord.com/channels/1/2"))
    saved = {"category": "discord", "message_id": "1100000000000000001",
             "author": "yara", "channel": "art-drops"}
    post = Post(source_id=None, artist_id=artist.id,
                external_post_id="1100000000000000001", raw_metadata=saved)
    db_sync.add(post)
    db_sync.flush()
    arc = store_dir / "20241226_1100000000000000001_01_BONUS.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("1.jpg", _patterned_jpeg(0))
    att = PostAttachment(
        post_id=post.id, artist_id=artist.id,
        sha256=hashlib.sha256(arc.read_bytes()).hexdigest(), path=str(arc),
        original_filename=arc.name, ext=".zip", size_bytes=arc.stat().st_size,
    )
    db_sync.add(att)
    db_sync.commit()

    summary = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert summary["members_imported"] == 1
    assert [p.id for p in db_sync.execute(select(Post)).scalars()] == [post.id]
    assert [a.id for a in db_sync.execute(select(PostAttachment)).scalars()] == [att.id]
    prov = db_sync.execute(select(ImageProvenance)).scalar_one()
    assert (prov.post_id, prov.from_attachment_id) == (post.id, att.id)
    db_sync.refresh(post)
    assert post.raw_metadata == saved


def _no_broker(monkeypatch):
    from backend.app.tasks import ml as ml_mod
    from backend.app.tasks import thumbnail as thumb_mod

    monkeypatch.setattr(thumb_mod.generate_thumbnail, "delay", lambda *a, **k: None)
    monkeypatch.setattr(ml_mod.embed_image, "delay", lambda *a, **k: None)


def _postless_zip(db_sync, store_dir, artist, name, members):
    """A filesystem-imported archive: stored, the artist's, with no post.
    `members` maps member name -> (bytes, zip date_time)."""
    arc = store_dir / name
    with zipfile.ZipFile(arc, "w") as zf:
        for member, (data, when) in members.items():
            zf.writestr(zipfile.ZipInfo(member, date_time=when), data)
    att = PostAttachment(
        post_id=None, artist_id=artist.id,
        sha256=hashlib.sha256(arc.read_bytes()).hexdigest(), path=str(arc),
        original_filename=name, ext=".zip", size_bytes=arc.stat().st_size,
    )
    db_sync.add(att)
    db_sync.commit()
    return att


def test_a_postless_archive_moves_onto_the_post_its_name_names(
    db_sync, tmp_path, monkeypatch,
):
    """gallery-dl names an attachment "<date>_<post id>_<file>". An archive
    filed with no post, whose name carries the id of one of the artist's
    posts, is moved onto that post, and its members take the post's date.
    The legacy library's source-less copy of the same post loses to the
    sourced one."""
    from datetime import UTC, datetime

    _no_broker(monkeypatch)
    content_root = tmp_path / "images"
    store_dir = content_root / "attachments" / "aaa"
    store_dir.mkdir(parents=True)
    artist = Artist(name="Sam", slug="sam")
    db_sync.add(artist)
    db_sync.flush()
    source = Source(artist_id=artist.id, platform="patreon",
                    url="https://patreon.com/sam")
    db_sync.add(source)
    db_sync.flush()
    published = datetime(2023, 4, 1, 15, 0, tzinfo=UTC)
    post = Post(source_id=source.id, artist_id=artist.id,
                external_post_id="80887744", post_date=published)
    legacy = Post(source_id=None, artist_id=artist.id,
                  external_post_id="80887744", post_date=published)
    db_sync.add_all([post, legacy])
    db_sync.commit()
    att = _postless_zip(db_sync, store_dir, artist, "20230401_80887744_Samus.zip",
                        {"1.jpg": (_patterned_jpeg(0), (2023, 3, 30, 9, 0, 0))})

    summary = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert summary["linked_to_post"] == 1
    assert summary["without_post"] == 0
    assert summary["members_imported"] == 1
    db_sync.refresh(att)
    assert att.post_id == post.id
    assert att.extracted_at is not None
    image = db_sync.execute(select(ImageRecord)).scalar_one()
    assert image.primary_post_id == post.id
    assert image.effective_date == published
    prov = db_sync.execute(select(ImageProvenance)).scalar_one()
    assert (prov.post_id, prov.from_attachment_id) == (post.id, att.id)


def test_a_postless_archives_members_are_dated_by_the_archive_and_it_is_not_checked_twice(
    db_sync, tmp_path, monkeypatch,
):
    """Members of an archive no post claims take the archive's newest file
    time, not the moment they were imported (which would sort them as new).
    The archive is stamped as checked, and the next pass leaves it alone."""
    from datetime import UTC, datetime

    _no_broker(monkeypatch)
    content_root = tmp_path / "images"
    store_dir = content_root / "attachments" / "bbb"
    store_dir.mkdir(parents=True)
    artist = Artist(name="Ivy", slug="ivy")
    db_sync.add(artist)
    db_sync.commit()
    att = _postless_zip(db_sync, store_dir, artist, "17_pack.zip", {
        "1.jpg": (_patterned_jpeg(0), (2019, 5, 1, 8, 0, 0)),
        "2.jpg": (_patterned_jpeg(1), (2019, 5, 6, 12, 30, 0)),
        "notes.txt": (b"hi", (1980, 1, 1, 0, 0, 0)),
    })

    summary = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert summary["without_post"] == 1
    assert summary["members_imported"] == 2
    made = datetime(2019, 5, 6, 12, 30, tzinfo=UTC)
    images = db_sync.execute(select(ImageRecord)).scalars().all()
    assert [(i.effective_date, i.earliest_post_date) for i in images] == [(made, made)] * 2
    db_sync.refresh(att)
    assert att.post_id is None
    assert att.extracted_at is not None

    called = []
    monkeypatch.setattr(cleanup_service, "_reextract_archive_to_post",
                        lambda *a, **k: called.append(a) or [])
    again = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert again["already_extracted"] == 1
    assert called == []


def test_post_id_in_name():
    assert cleanup_service._post_id_in_name("20230401_80887744_Samus.zip") == "80887744"
    assert cleanup_service._post_id_in_name("134353289_attachment_501119071_x.rar") == "134353289"
    assert cleanup_service._post_id_in_name("20210630_Demons.zip") is None
    assert cleanup_service._post_id_in_name("17_Dropbox DL-Images.zip") is None
    assert cleanup_service._post_id_in_name(None) is None


def test_reextract_passes_over_an_archive_whose_members_are_recorded(
    db_sync, tmp_path, monkeypatch,
):
    content_root = tmp_path / "images"
    store_dir = content_root / "attachments" / "fed"
    store_dir.mkdir(parents=True)
    artist = Artist(name="Dee", slug="dee")
    db_sync.add(artist)
    db_sync.flush()
    post = Post(artist_id=artist.id, external_post_id="1")
    db_sync.add(post)
    db_sync.flush()
    arc = store_dir / "done.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("1.jpg", _patterned_jpeg(0))
    att = PostAttachment(
        post_id=post.id, artist_id=artist.id,
        sha256=hashlib.sha256(arc.read_bytes()).hexdigest(), path=str(arc),
        original_filename=arc.name, ext=".zip", size_bytes=arc.stat().st_size,
    )
    img = ImageRecord(path=str(content_root / "dee" / "x.jpg"), sha256="0" * 64,
                      size_bytes=1, mime="image/jpeg", origin="downloaded")
    db_sync.add_all([att, img])
    db_sync.flush()
    db_sync.add(ImageProvenance(image_record_id=img.id, post_id=post.id,
                                from_attachment_id=att.id))
    db_sync.commit()

    called = []
    monkeypatch.setattr(cleanup_service, "_reextract_archive_to_post",
                        lambda *a, **k: called.append(a) or [])
    summary = cleanup_service.reextract_archive_attachments(db_sync, content_root=content_root)
    assert summary["already_extracted"] == 1
    assert called == []


def test_a_stale_reextract_chunk_stops_and_a_manual_start_takes_over(
    monkeypatch, _redis_markers,
):
    """Celery redelivers a chunk killed by a restart about an hour later. If the
    chain has moved on (or been started again by hand), that copy must stop
    rather than run a second chain; a copy that still matches resumes the run."""
    from backend.app.tasks import admin as admin_tasks

    scanned_after: list[int] = []

    def fake_reextract(session, *, content_root, time_budget_seconds, after_id):
        scanned_after.append(after_id)
        if after_id < 20:
            return {"partial": True, "resume_after_id": after_id + 10}
        return {"partial": False, "resume_after_id": after_id}

    queued: list[int] = []
    monkeypatch.setattr(cleanup_service, "reextract_archive_attachments", fake_reextract)
    monkeypatch.setattr(
        admin_tasks.reextract_archive_attachments_task, "delay", queued.append,
    )
    task = admin_tasks.reextract_archive_attachments_task

    admin_tasks.start_reextract(0)
    assert queued == [0]
    task.run(0)
    assert queued == [0, 10]

    # The first chunk redelivered after a restart: the chain is past it.
    assert task.run(0)["skipped"]
    assert scanned_after == [0]

    # A start by hand takes over; the old chain's next chunk then stops.
    admin_tasks.start_reextract(15)
    assert task.run(10)["skipped"]
    task.run(15)
    task.run(25)
    assert scanned_after == [0, 15, 25]
    assert admin_tasks._REEXTRACT_CURSOR not in _redis_markers.keys


def test_a_volume_of_a_split_rar_is_staged_under_its_volume_name(tmp_path):
    """rarfile reads a volume's number from its name, and refuses a volume
    called plain archive.rar."""
    stored = tmp_path / "store" / "ab12.rar"
    stored.parent.mkdir()
    stored.write_bytes(b"Rar!\x1a\x07\x01\x00")
    staged = []

    class _Importer:
        def attach_in_place(self, path, **_kw):
            staged.append(path.name)
            return type("Result", (), {"member_image_ids": []})()

    artist = type("Artist", (), {"slug": "dee"})()
    for name in ("Pack Vol.Part2.RAR", "pack.rar", None):
        cleanup_service._reextract_archive_to_post(
            _Importer(), stored, None, None, artist, tmp_path / "images",
            folder="pack", name=name,
        )
    assert staged == ["archive.part2.rar", "archive.rar", "archive.rar"]
