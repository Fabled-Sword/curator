"""Importing a file a Hydrus export folder wrote: its sidecar's tags are kept
for the picture (models.sidecar_tag) without applying any, the sidecar itself
is not imported as content, and a re-export with changed tags replaces them
on the same picture."""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from backend.app.models import ImageRecord, ImportSettings, Post, sidecar_tag
from backend.app.models.tag import image_tag
from backend.app.services.importer import Importer
from backend.app.services.thumbnailer import Thumbnailer

pytestmark = pytest.mark.integration


@pytest.fixture
def layout(tmp_path):
    import_root, content_root = tmp_path / "import", tmp_path / "images"
    import_root.mkdir()
    content_root.mkdir()
    return import_root, content_root


@pytest.fixture
def importer(db_sync, layout):
    import_root, content_root = layout
    settings = db_sync.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    return Importer(
        session=db_sync, content_root=content_root, import_root=import_root,
        thumbnailer=Thumbnailer(thumbs_dir=content_root / "thumbs"), settings=settings,
    )


def _jpeg(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (800, 600), color=(240, 240, 240))
    ImageDraw.Draw(im).rectangle((100, 80, 400, 300), fill=(30, 90, 160))
    im.save(path, "JPEG")


def _tags(db, image_id):
    return sorted(db.execute(
        select(sidecar_tag.c.name).where(sidecar_tag.c.image_record_id == image_id)
    ).scalars())


def test_hydrus_txt_tags_are_kept_and_not_applied(importer, layout, db_sync):
    import_root, _ = layout
    pic = import_root / "hydrus" / "abc.jpg"
    _jpeg(pic)
    Path(str(pic) + ".txt").write_text("character:alice\nblue sky\n")
    result = importer.import_one(pic)
    assert result.status == "imported"
    assert _tags(db_sync, result.image_id) == ["blue sky", "character:alice"]
    applied = db_sync.execute(
        select(func.count()).select_from(image_tag)
        .where(image_tag.c.image_record_id == result.image_id)
    ).scalar()
    assert applied == 0
    sidecar = importer.import_one(Path(str(pic) + ".txt"))
    assert sidecar.status == "skipped"


def test_a_reexport_replaces_the_tags_on_the_same_picture(importer, layout, db_sync):
    import_root, _ = layout
    pic = import_root / "hydrus" / "def.jpg"
    _jpeg(pic)
    txt = Path(str(pic) + ".txt")
    txt.write_text("cat\ndog\n")
    first = importer.import_one(pic)
    txt.write_text("cat\nbird\n")
    again = importer.import_one(pic)
    assert again.image_id == first.image_id
    assert db_sync.execute(select(func.count()).select_from(ImageRecord)).scalar() == 1
    assert _tags(db_sync, first.image_id) == ["bird", "cat"]


def test_a_hydrus_json_list_makes_no_post(importer, layout, db_sync):
    import_root, _ = layout
    pic = import_root / "hydrus" / "ghi.jpg"
    _jpeg(pic)
    Path(str(pic) + ".json").write_text('["series:wonderland", "cat"]')
    result = importer.import_one(pic)
    assert _tags(db_sync, result.image_id) == ["cat", "series:wonderland"]
    assert db_sync.execute(select(func.count()).select_from(Post)).scalar() == 0
