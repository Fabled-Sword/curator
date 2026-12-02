"""Archive → import media members + store the archive."""

import io
import json
import zipfile

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.app.models import (
    Artist,
    ImageProvenance,
    ImageRecord,
    ImportSettings,
    Post,
    PostAttachment,
)
from backend.app.services.importer import Importer
from backend.app.services.thumbnailer import Thumbnailer
from tests.doubles import mark_zip_encrypted, write_encrypted_zip

pytestmark = pytest.mark.integration


@pytest.fixture
def import_layout(tmp_path):
    import_root = tmp_path / "import"
    content_root = tmp_path / "images"
    import_root.mkdir()
    content_root.mkdir()
    return import_root, content_root


@pytest.fixture
def importer(db_sync, import_layout):
    import_root, content_root = import_layout
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    return Importer(
        session=db_sync, content_root=content_root, import_root=import_root,
        thumbnailer=Thumbnailer(thumbs_dir=content_root / "thumbs"), settings=settings,
    )


def _jpeg_bytes(color):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, "JPEG")
    return buf.getvalue()


def _split_bytes(orient):
    """Structured half/half image — solid colors phash-collapse (distance
    0); orthogonal splits are distinct only at phash_threshold=0 (see
    reference-phash-test-images)."""
    im = Image.new("L", (256, 256), 0)
    px = im.load()
    for y in range(256):
        for x in range(256):
            if (x / 256 if orient == "v" else y / 256) >= 0.5:
                px[x, y] = 255
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG")
    return buf.getvalue()


def test_archive_imports_members_and_stores_archive(importer, import_layout):
    import_root, _ = import_layout
    # Distinct structure + threshold 0 so BOTH members import (solid
    # colors would phash-collapse; reference-phash-test-images).
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "set.cbz"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("a.jpg", _split_bytes("v"))
        zf.writestr("b.jpg", _split_bytes("h"))
        zf.writestr("readme.txt", b"hello")
    arc.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "777", "title": "Set"}))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2

    imgs = importer.session.execute(select(ImageRecord)).scalars().all()
    assert len(imgs) == 2
    post = importer.session.execute(select(Post)).scalar_one()
    provs = importer.session.execute(
        select(func.count()).select_from(ImageProvenance)
    ).scalar_one()
    assert provs == 2  # one Post, both members
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.original_filename == "set.cbz"
    assert att.post_id == post.id


def test_nested_archive_members_imported(importer, import_layout):
    """A 'high-res' pack that wraps a nested archive must still import the
    nested images and link them to the post — not silently drop them (incase's
    per-chapter .rar inside an outer 'High Resolution files' pack)."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0  # v/h splits are distinct only at 0
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("p1.jpg", _split_bytes("v"))
        zf.writestr("p2.jpg", _split_bytes("h"))
    arc = import_root / "Nessie" / "hr.cbz"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("chapter.zip", inner.getvalue())  # nested archive, no direct media
    arc.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "900", "title": "HR Pack"}))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2  # both nested images surfaced

    assert importer.session.execute(
        select(func.count()).select_from(ImageRecord)
    ).scalar_one() == 2
    post = importer.session.execute(select(Post)).scalar_one()
    provs = importer.session.execute(
        select(func.count()).select_from(ImageProvenance)
    ).scalar_one()
    assert provs == 2  # both nested members linked to the one outer post
    # The outer pack is still preserved as an attachment.
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.original_filename == "hr.cbz"
    assert att.post_id == post.id


def test_archive_all_deduped_is_benign_not_flagged(importer, import_layout):
    """Reason string: when every image in an archive already exists
    (cross-posted), the images re-link to the new post and the archive is NOT
    flagged as an unextracted-archive problem (no error set)."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    pv, ph = _split_bytes("v"), _split_bytes("h")
    first = import_root / "Dup" / "a.cbz"
    first.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(first, "w") as zf:
        zf.writestr("a.jpg", pv)
        zf.writestr("b.jpg", ph)
    first.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "111", "title": "First"}))
    assert importer.import_one(first).status == "imported"

    second = import_root / "Dup" / "b.cbz"  # different post, same two images
    with zipfile.ZipFile(second, "w") as zf:
        zf.writestr("a.jpg", pv)
        zf.writestr("b.jpg", ph)
    second.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "222", "title": "Second"}))

    r = importer.import_one(second)
    assert r.status == "attached"
    assert r.error is None  # benign all-deduped — NOT a flagged problem

    assert importer.session.execute(
        select(func.count()).select_from(ImageRecord)
    ).scalar_one() == 2  # no new records
    provs = importer.session.execute(
        select(func.count()).select_from(ImageProvenance)
    ).scalar_one()
    assert provs == 4  # 2 images × 2 posts (enrich-on-duplicate)


def test_archive_members_record_containing_archive(importer, import_layout):
    """Each extracted member's provenance row records the archive
    PostAttachment it came out of, so provenance can show the one archive a file
    lives inside."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "set.cbz"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("a.jpg", _split_bytes("v"))
        zf.writestr("b.jpg", _split_bytes("h"))
    arc.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "777", "title": "Set"}))

    importer.import_one(arc)
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    provs = importer.session.execute(select(ImageProvenance)).scalars().all()
    assert len(provs) == 2
    assert all(p.from_attachment_id == att.id for p in provs)


def test_nested_archive_member_records_outer_archive(importer, import_layout):
    """Nested members link to the OUTER stored archive — the only one persisted
    as a PostAttachment (the inner archive lives in a tempdir)."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("p1.jpg", _split_bytes("v"))
        zf.writestr("p2.jpg", _split_bytes("h"))
    arc = import_root / "Nessie" / "hr.cbz"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("chapter.zip", inner.getvalue())
    arc.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "900", "title": "HR Pack"}))

    importer.import_one(arc)
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    provs = importer.session.execute(select(ImageProvenance)).scalars().all()
    assert len(provs) == 2
    assert all(p.from_attachment_id == att.id for p in provs)


def test_deduped_archive_member_records_each_posts_archive(importer, import_layout):
    """A member re-shipped in a second post's archive gets its NEW provenance row
    (for the second post) stamped with the SECOND archive — the UPDATE-of-existing
    path the reextract backfill relies on. Each post's rows point at its own
    archive."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    pv, ph = _split_bytes("v"), _split_bytes("h")
    first = import_root / "Dup" / "a.cbz"
    first.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(first, "w") as zf:
        zf.writestr("a.jpg", pv)
        zf.writestr("b.jpg", ph)
    first.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "111", "title": "First"}))
    importer.import_one(first)

    second = import_root / "Dup" / "b.cbz"  # different post, same two images
    with zipfile.ZipFile(second, "w") as zf:
        zf.writestr("a.jpg", pv)
        zf.writestr("b.jpg", ph)
    second.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "222", "title": "Second"}))
    importer.import_one(second)

    posts = {p.external_post_id: p.id for p in
             importer.session.execute(select(Post)).scalars().all()}
    atts = {a.post_id: a.id for a in
            importer.session.execute(select(PostAttachment)).scalars().all()}
    provs = importer.session.execute(select(ImageProvenance)).scalars().all()
    assert len(provs) == 4  # 2 images × 2 posts
    for p in provs:
        assert p.from_attachment_id == atts[p.post_id]
    assert atts[posts["111"]] != atts[posts["222"]]


def test_corrupt_archive_still_stored(importer, import_layout):
    import_root, _ = import_layout
    arc = import_root / "Bob" / "broken.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    arc.write_bytes(b"definitely not a zip")
    r = importer.import_one(arc)
    assert r.status == "attached"
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.original_filename == "broken.zip"
    assert importer.session.execute(
        select(func.count()).select_from(ImageRecord)
    ).scalar_one() == 0


def test_an_archive_with_one_damaged_member_imports_the_rest(importer, import_layout):
    """A download cut short or one corrupted file costs only that file: the
    integrity test names it, and the members around it are imported."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "chapter.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("01.jpg", _split_bytes("v"))
        zf.writestr("02.jpg", b"B" * 64)
        zf.writestr("03.jpg", _split_bytes("h"))
    arc.write_bytes(arc.read_bytes().replace(b"B" * 64, b"B" * 63 + b"X"))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2
    assert importer.session.execute(
        select(func.count()).select_from(PostAttachment)
    ).scalar_one() == 1


def test_a_password_protected_archive_is_stored_whole_and_named(importer, import_layout):
    import_root, _ = import_layout
    arc = import_root / "Bob" / "commercial.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("01.jpg", _split_bytes("v"))
        zf.writestr("02.jpg", _split_bytes("h"))
    mark_zip_encrypted(arc)

    r = importer.import_one(arc)
    assert r.status == "attached"
    assert r.error == "password-protected, captured unextracted: 2 of 2 files are encrypted"
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.original_filename == "commercial.zip"
    assert importer.session.execute(
        select(func.count()).select_from(ImageRecord)
    ).scalar_one() == 0


def test_a_password_protected_archive_opens_with_the_password_in_its_post(
    importer, import_layout,
):
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "commercial.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    write_encrypted_zip(
        arc, {"01.jpg": _split_bytes("v"), "02.jpg": _split_bytes("h")}, "k3y-2026", aes=True,
    )
    arc.with_suffix(".zip.json").write_text(json.dumps({
        "category": "patreon", "id": "902", "title": "Commercial pack",
        "content": "<p>Thank you!</p><p>Password: k3y-2026</p>",
    }))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2
    post = importer.session.execute(select(Post)).scalar_one()
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.post_id == post.id and att.extracted_at is not None


def test_an_archive_with_no_room_to_extract_is_left_for_the_next_re_extract(
    importer, import_layout, monkeypatch,
):
    """Nothing is wrong with the archive, so it is stored unchecked rather than
    marked as done."""
    from backend.app.utils import safe_probe

    import_root, _ = import_layout
    arc = import_root / "Bob" / "pack.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("01.jpg", _split_bytes("v"))
    monkeypatch.setattr(safe_probe, "probe_archive", lambda _p, **_kw: safe_probe.ProbeResult(
        ok=False, deferred=True, reason="its contents need more than the 0.0 GiB free",
    ))

    r = importer.import_one(arc)
    assert r.status == "attached"
    assert r.error == (
        "no room to extract, captured unextracted: its contents need more than the 0.0 GiB free"
    )
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.extracted_at is None


def test_an_archive_with_one_encrypted_file_imports_the_rest(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "mixed.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("01.jpg", _split_bytes("v"))
        zf.writestr("02.jpg", b"B" * 64)
        zf.writestr("03.jpg", _split_bytes("h"))
    mark_zip_encrypted(arc, {"02.jpg"})

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2


def test_reimport_archive_is_idempotent(importer, import_layout):
    import_root, _ = import_layout
    arc = import_root / "Bob" / "set.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("a.jpg", _jpeg_bytes((1, 2, 3)))
    importer.import_one(arc)
    importer.import_one(arc)
    assert importer.session.execute(
        select(func.count()).select_from(PostAttachment)
    ).scalar_one() == 1


def test_a_game_build_is_kept_whole_and_its_images_left_alone(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "MyGame-1.0-pc.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("MyGame/lib/py3-windows-x86_64/python.exe", b"MZ")
        zf.writestr("MyGame/game/images/cg01.jpg", _split_bytes("v"))
        zf.writestr("MyGame/game/script.rpyc", b"\x00")

    r = importer.import_one(arc)
    assert r.status == "attached"
    assert importer.session.execute(select(func.count()).select_from(ImageRecord)).scalar_one() == 0
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.original_filename == "MyGame-1.0-pc.zip"


def test_a_game_build_inside_an_art_pack_is_skipped_and_the_art_imported(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    game = io.BytesIO()
    with zipfile.ZipFile(game, "w") as zf:
        zf.writestr("Game_Data/sharedassets0.assets", b"\x00")
        zf.writestr("Game_Data/sprite.jpg", _split_bytes("h"))
    arc = import_root / "Bob" / "pack.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("art.jpg", _split_bytes("v"))
        zf.writestr("bonus/game.zip", game.getvalue())

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 1
    assert importer.session.execute(select(func.count()).select_from(ImageRecord)).scalar_one() == 1


def test_a_game_build_is_recognised_before_the_integrity_test(
    importer, import_layout, monkeypatch,
):
    """A multi-gigabyte build would spend minutes in the probe's read-everything
    test, only to be kept whole anyway, so its directory decides first."""
    from backend.app.utils import safe_probe

    def _no_probe(_path, **_kw):
        raise AssertionError("a software build went through the archive probe")
    monkeypatch.setattr(safe_probe, "probe_archive", _no_probe)
    import_root, _ = import_layout
    arc = import_root / "Bob" / "MyGame-2.0-pc.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("MyGame/MyGame.exe", b"MZ")
        zf.writestr("MyGame/game/images/cg01.jpg", _split_bytes("v"))

    assert importer.import_one(arc).status == "attached"
    assert importer.session.execute(select(func.count()).select_from(ImageRecord)).scalar_one() == 0


_COMICINFO = b"""<?xml version="1.0" encoding="utf-8"?>
<ComicInfo xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Title>Summer Sketches</Title>
  <Summary>Twelve warm-up pages.</Summary>
  <Year>2024</Year><Month>7</Month><Day>3</Day>
  <Penciller>Carol Lines, Dave Helper</Penciller>
  <Web>https://example.test/carol/summer-sketches</Web>
</ComicInfo>"""


def test_a_comic_archive_with_no_sidecar_is_described_by_its_comicinfo(
    importer, import_layout,
):
    """The archive sits at the import root, so no folder names an artist:
    the artist, title, text, date and link all come from ComicInfo.xml."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "summer.cbz"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("ComicInfo.xml", _COMICINFO)
        zf.writestr("01.jpg", _split_bytes("v"))
        zf.writestr("02.jpg", _split_bytes("h"))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2

    post = importer.session.execute(select(Post)).scalar_one()
    assert post.post_title == "Summer Sketches"
    assert post.description == "Twelve warm-up pages."
    assert post.post_url == "https://example.test/carol/summer-sketches"
    assert post.post_date.date().isoformat() == "2024-07-03"
    assert importer.session.get(Artist, post.artist_id).name == "Carol Lines"
    imgs = importer.session.execute(select(ImageRecord)).scalars().all()
    assert {i.artist_id for i in imgs} == {post.artist_id}
    att = importer.session.execute(select(PostAttachment)).scalar_one()
    assert att.post_id == post.id


def test_a_sidecar_beside_the_archive_wins_over_its_comicinfo(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "set.cbz"
    arc.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("ComicInfo.xml", _COMICINFO)
        zf.writestr("01.jpg", _split_bytes("v"))
    arc.with_suffix(".cbz.json").write_text(json.dumps(
        {"category": "patreon", "id": "778", "title": "From the sidecar"}))

    importer.import_one(arc)

    post = importer.session.execute(select(Post)).scalar_one()
    assert post.post_title == "From the sidecar"
    assert importer.session.get(Artist, post.artist_id).slug == "bob"


def test_a_password_the_sidecar_lists_opens_the_archive(importer, import_layout):
    """No label in the post's text to find it by; the downloader recorded it."""
    import_root, _ = import_layout
    importer.settings.phash_threshold = 0
    arc = import_root / "Bob" / "locked.zip"
    arc.parent.mkdir(parents=True, exist_ok=True)
    write_encrypted_zip(
        arc, {"01.jpg": _split_bytes("v"), "02.jpg": _split_bytes("h")}, "s3cret!", aes=True,
    )
    arc.with_suffix(".zip.json").write_text(json.dumps({
        "category": "patreon", "id": "903", "title": "Pack",
        "content": "<p>Enjoy!</p>", "passwords": ["s3cret!"],
    }))

    r = importer.import_one(arc)
    assert r.status == "imported"
    assert len(r.member_image_ids) == 2


def test_gallery_dl_output_imports_under_its_creator(importer, import_layout):
    """gallery-dl's default layout, `gallery-dl/<site>/<creator>/…`, with its
    own sidecars and nothing else: the creator is the artist, the post comes
    from the sidecar, and the library keeps `<artist>/<site>/…`."""
    import_root, content_root = import_layout
    post_dir = import_root / "gallery-dl" / "patreon" / "Alice Art" / "123_Title"
    post_dir.mkdir(parents=True)
    pic = post_dir / "01_page.jpg"
    pic.write_bytes(_split_bytes("v"))
    (post_dir / "page.json").write_text(json.dumps({
        "category": "patreon", "id": 123, "title": "Title",
        "content": "<p>Hello</p>", "date": "2024-05-06 07:08:09",
    }))

    r = importer.import_one(pic)
    assert r.status == "imported"

    img = importer.session.get(ImageRecord, r.image_id)
    artist = importer.session.get(Artist, img.artist_id)
    assert artist.slug == "alice-art"
    assert img.path.startswith(str(content_root / "alice-art" / "patreon" / "123_Title") + "/")
    post = importer.session.execute(select(Post)).scalar_one()
    assert (post.external_post_id, post.post_title, post.artist_id) == ("123", "Title", artist.id)
