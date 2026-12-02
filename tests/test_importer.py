"""Importer integration tests.

These exercise the real Importer against a real Postgres + a real filesystem
(via tmp_path). The DB fixture rolls back after each test so the import_root
fixture is fresh per-test.
"""

import json
import os
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from backend.app.models import Artist, ImageRecord, ImportSettings, Post
from backend.app.services.importer import Importer, SkipReason
from backend.app.services.thumbnailer import Thumbnailer

pytestmark = pytest.mark.integration


@pytest.fixture
def import_layout(tmp_path):
    import_root = tmp_path / "import"
    content_root = tmp_path / "images"
    import_root.mkdir()
    content_root.mkdir()
    return import_root, content_root


def _make_jpeg(path: Path, size: tuple[int, int] = (800, 600)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color=(120, 200, 80)).save(path, "JPEG")


def _make_png_rgba(path: Path, size: tuple[int, int], alpha: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color=(120, 200, 80, alpha)).save(path, "PNG")


@pytest.fixture
def importer(db_sync, import_layout):
    import_root, content_root = import_layout
    settings = db_sync.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    thumbnailer = Thumbnailer(thumbs_dir=content_root / "thumbs")
    return Importer(
        session=db_sync,
        content_root=content_root,
        import_root=import_root,
        thumbnailer=thumbnailer,
        settings=settings,
    )


def test_import_one_happy_path(importer, import_layout):
    import_root, content_root = import_layout
    src = import_root / "Alice" / "first.jpg"
    _make_jpeg(src)
    result = importer.import_one(src)
    assert result.status == "imported"
    record = importer.session.get(ImageRecord, result.image_id)
    # Under the artist's SLUG, not the import folder's "Alice" — the import tree's capitalisation is an accident of how the
    # operator named a folder, and honouring it gave one artist two homes.
    assert record.path.startswith(str(content_root / "alice"))
    assert record.path.endswith(".jpg")


def test_library_path_uses_the_artist_slug_not_the_folder_name(
    importer, import_layout,
):
    """The regression that grew 57 duplicate artist directories: an import
    from `/import/Brindle/...` wrote `<images>/Brindle/...` while the downloader
    wrote `<images>/brindle/...` for the same Artist row."""
    import_root, content_root = import_layout
    src = import_root / "PaperKestrel" / "patreon" / "a.jpg"
    _make_jpeg(src)
    result = importer.import_one(src)

    record = importer.session.get(ImageRecord, result.image_id)
    artist = importer.session.execute(
        select(Artist).where(Artist.slug == "paperkestrel")
    ).scalar_one()
    assert artist.name == "PaperKestrel"
    # Artist segment canonicalised; the post hierarchy below it untouched.
    assert record.path.startswith(
        str(content_root / "paperkestrel" / "patreon")
    )
    assert not Path(record.path).is_relative_to(content_root / "PaperKestrel")


def test_import_links_the_file_and_leaves_the_import_folder_as_it_was(
    importer, import_layout,
):
    """On one filesystem the library gets a second name for the import
    folder's file: no extra space, and the folder another tool keeps (a
    downloader's hand-off folder) is not changed."""
    import_root, _ = import_layout
    src = import_root / "Alice" / "patreon" / "post" / "01_a.jpg"
    _make_jpeg(src)
    before = src.read_bytes()

    result = importer.import_one(src)

    assert result.status == "imported"
    assert result.placement == "linked"
    record = importer.session.get(ImageRecord, result.image_id)
    assert Path(record.path).samefile(src)
    assert src.stat().st_nlink == 2
    assert src.read_bytes() == before


def test_import_copies_when_the_library_is_on_another_mount(
    importer, import_layout, monkeypatch,
):
    def refuse(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", refuse)
    import_root, _ = import_layout
    src = import_root / "Alice" / "b.jpg"
    _make_jpeg(src)

    result = importer.import_one(src)

    assert result.status == "imported"
    assert result.placement == "copied"
    record = importer.session.get(ImageRecord, result.image_id)
    assert not Path(record.path).samefile(src)
    assert src.stat().st_nlink == 1
    assert src.exists()


def test_a_duplicate_places_nothing(importer, import_layout):
    import_root, _ = import_layout
    first = import_root / "Alice" / "first.jpg"
    again = import_root / "Bob" / "again.jpg"
    _make_jpeg(first)
    again.parent.mkdir(parents=True, exist_ok=True)
    again.write_bytes(first.read_bytes())
    importer.import_one(first)

    result = importer.import_one(again)

    assert result.status == "skipped"
    assert result.placement is None
    assert again.stat().st_nlink == 1


def test_a_post_record_with_no_files_files_its_post(importer, import_layout):
    """A post with no files arrives as its record alone; the import still
    gives the artist that post, with its title, body and date."""
    import_root, _ = import_layout
    record = import_root / "Alice" / "patreon" / "2026-11-01_123_Text only" / "_post.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "category": "patreon", "id": "123", "title": "Text only",
        "content": "<p>Hello</p>", "date": "2026-11-01T10:00:00",
        "artist": "Alice",
    }), "utf-8")

    result = importer.import_one(record)

    assert result.status == "recorded"
    post = importer.session.execute(
        select(Post).where(Post.external_post_id == "123")
    ).scalar_one()
    assert post.post_title == "Text only"
    assert post.post_date is not None
    artist = importer.session.get(Artist, post.artist_id)
    assert artist.slug == "alice"


def test_a_post_record_and_its_file_share_one_post(importer, import_layout):
    import_root, _ = import_layout
    folder = import_root / "Alice" / "patreon" / "2026-11-01_124_Pictures"
    media = folder / "01_a.jpg"
    _make_jpeg(media)
    facts = {"category": "patreon", "id": "124", "title": "Pictures", "artist": "Alice"}
    (folder / "01_a.jpg.json").write_text(json.dumps(facts), "utf-8")
    (folder / "_post.json").write_text(json.dumps(facts), "utf-8")

    importer.import_one(folder / "_post.json")
    importer.import_one(media)

    posts = importer.session.execute(
        select(Post).where(Post.external_post_id == "124")
    ).scalars().all()
    assert len(posts) == 1


def test_an_unreadable_post_record_is_skipped(importer, import_layout):
    import_root, _ = import_layout
    record = import_root / "Alice" / "_post.json"
    record.parent.mkdir(parents=True)
    record.write_text("not json", "utf-8")

    result = importer.import_one(record)

    assert result.status == "skipped"


def test_folder_creates_artist_and_links_artist_id(importer, import_layout):
    # Folder import creates the Artist and sets the canonical
    # image_record.artist_id — no artist-kind Tag (that path was retired;
    # the no-tag invariant is covered by test_importer_artist_id.py).
    import_root, _ = import_layout
    src = import_root / "Alice" / "first.jpg"
    _make_jpeg(src)
    result = importer.import_one(src)

    artist = importer.session.execute(
        select(Artist).where(Artist.slug == "alice")
    ).scalar_one()
    assert artist.name == "Alice"

    record = importer.session.get(ImageRecord, result.image_id)
    assert record.artist_id == artist.id


def test_dedup_by_hash(importer, import_layout):
    import_root, _ = import_layout
    src1 = import_root / "Alice" / "first.jpg"
    src2 = import_root / "Bob" / "duplicate.jpg"
    _make_jpeg(src1)
    src2.parent.mkdir(parents=True, exist_ok=True)
    src2.write_bytes(src1.read_bytes())

    r1 = importer.import_one(src1)
    r2 = importer.import_one(src2)
    assert r1.status == "imported"
    assert r2.status == "skipped"
    assert r2.skip_reason == SkipReason.duplicate_hash


def test_min_width_filter(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.min_width = 1000  # mutate the in-memory copy for this test
    src = import_root / "small.jpg"
    _make_jpeg(src, size=(500, 500))
    result = importer.import_one(src)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.too_small


def test_transparent_filter(importer, import_layout):
    import_root, _ = import_layout
    importer.settings.skip_transparent = True
    importer.settings.transparency_threshold = 0.5
    src = import_root / "ghost.png"
    _make_png_rgba(src, size=(100, 100), alpha=0)  # fully transparent
    result = importer.import_one(src)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.too_transparent


def test_single_color_filter(importer, import_layout):
    """The skip_single_color setting existed long before it was wired
    (the audit module's docstring said so); wired 2026-07-02 using the same
    canonical predicate as the Cleanup audit. Solid fill skips when enabled,
    imports when disabled (the default)."""
    from PIL import Image as PILImage

    import_root, _ = import_layout
    solid = import_root / "solid.png"
    solid.parent.mkdir(parents=True, exist_ok=True)
    PILImage.new("RGB", (100, 100), (12, 34, 56)).save(solid)

    importer.settings.skip_single_color = True
    importer.settings.single_color_threshold = 0.95
    result = importer.import_one(solid)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.single_color

    importer.settings.skip_single_color = False
    solid2 = import_root / "solid2.png"
    PILImage.new("RGB", (100, 100), (200, 10, 10)).save(solid2)
    assert importer.import_one(solid2).status == "imported"


def test_unsupported_extension(importer, import_layout):
    # Non-media is no longer skipped — it's captured as a
    # PostAttachment so nothing a post contained is lost.
    import_root, _ = import_layout
    src = import_root / "Alice" / "notes.txt"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("hello")
    result = importer.import_one(src)
    assert result.status == "attached"


def test_root_level_file_has_no_artist(importer, import_layout):
    import_root, _ = import_layout
    src = import_root / "loose.jpg"
    _make_jpeg(src)
    importer.import_one(src)
    artists = importer.session.execute(select(Artist)).scalars().all()
    assert artists == []


def test_pil_load_oserror_in_transparency_check_skips_not_raises(
    importer, import_layout, monkeypatch,
):
    """PIL.verify() only validates header structure — broken pixel data
    only surfaces when load() actually decodes. The importer must catch
    the OSError and return a skipped: invalid_image result so the Celery
    autoretry loop doesn't bounce the same broken file forever.
    A corrupt JPEG is the real case."""
    import_root, _ = import_layout
    src = import_root / "Bob" / "corrupt.png"
    # Make a real RGBA PNG so the has_alpha path engages.
    _make_png_rgba(src, (100, 100), alpha=128)

    importer.settings.skip_transparent = True
    importer.settings.transparency_threshold = 0.5

    # Force the next _transparency_pct call to raise as if PIL's load()
    # blew up on truncated pixel data.
    def _boom(_self, _src):
        raise OSError("broken data stream when reading image file")
    monkeypatch.setattr(
        type(importer), "_transparency_pct", _boom,
    )

    result = importer.import_one(src)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.invalid_image
    assert "transparency check" in (result.error or "")


def test_downloaded_file_with_broken_pixels_skips_not_raises(
    importer, import_layout, monkeypatch,
):
    """A downloaded file goes through the same filters as an imported one, so
    a decode error there is a skip; raised, it would end the download run
    before the rest of its files were attached."""
    _, content_root = import_layout
    path = content_root / "Bob" / "corrupt.png"
    _make_png_rgba(path, (100, 100), alpha=128)
    importer.settings.skip_transparent = True
    importer.settings.transparency_threshold = 0.5

    def _boom(_self, _src):
        raise OSError("broken data stream when reading image file")
    monkeypatch.setattr(type(importer), "_transparency_pct", _boom)

    result = importer.attach_in_place(path)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.invalid_image
    assert "transparency check" in (result.error or "")


def test_pil_load_oserror_in_phash_compute_skips_not_raises(
    importer, import_layout, monkeypatch,
):
    """Same shape as the transparency-check guard, but for the phash
    compute block — the OTHER place PIL.load() runs implicitly during
    the dedup pipeline."""
    import_root, _ = import_layout
    src = import_root / "Carol" / "corrupt.jpg"
    _make_jpeg(src)

    # Disable transparency check so we reach the phash compute block.
    importer.settings.skip_transparent = False

    from backend.app.services import importer as importer_module

    def _boom(_im):
        raise OSError("broken data stream when reading image file")
    monkeypatch.setattr(importer_module, "compute_phash", _boom)

    result = importer.import_one(src)
    assert result.status == "skipped"
    assert result.skip_reason == SkipReason.invalid_image
    assert "phash compute" in (result.error or "")
