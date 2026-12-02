"""Importing from the import folder's `collections/<name>/`: the picture gets
no artist, joins the collection of that name (made when there is none, matched
ignoring case), and lives in the library under `_collections/<slug>/`. A copy
of a picture the library already has puts that picture in the collection."""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from backend.app.models import Artist, Collection, ImageRecord, ImportSettings, collection_image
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


def _jpeg(path: Path, color=(120, 200, 80)):
    """A picture whose content follows `color`: a block placed by it on a
    plain ground, so two colours never look alike to the near-duplicate check
    and the same colour always gives the same bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (800, 600), color=(240, 240, 240))
    x, y = color[0] * 2, color[1] * 2
    ImageDraw.Draw(im).rectangle((x, y, x + 200, y + 150), fill=color)
    im.save(path, "JPEG")


def _members(db, collection_id):
    return set(db.execute(
        select(collection_image.c.image_record_id)
        .where(collection_image.c.collection_id == collection_id)
    ).scalars())


def test_a_collections_folder_makes_the_collection(importer, layout, db_sync):
    import_root, content_root = layout
    src = import_root / "collections" / "Reaction  Images" / "cats" / "a.jpg"
    _jpeg(src)
    result = importer.import_one(src)
    assert result.status == "imported"
    rec = db_sync.get(ImageRecord, result.image_id)
    assert rec.artist_id is None
    assert rec.path.startswith(str(content_root / "_collections" / "reaction-images" / "cats"))
    coll = db_sync.execute(select(Collection)).scalar_one()
    assert (coll.name, coll.slug) == ("Reaction Images", "reaction-images")
    assert _members(db_sync, coll.id) == {rec.id}
    assert db_sync.execute(select(Artist).where(Artist.slug == "collections")).first() is None


def test_the_folder_name_matches_an_existing_collection_ignoring_case(importer, layout, db_sync):
    import_root, _ = layout
    made = Collection(name="Memes", slug="memes")
    db_sync.add(made)
    db_sync.flush()
    src = import_root / "collections" / "memes" / "b.jpg"
    _jpeg(src, color=(10, 20, 30))
    result = importer.import_one(src)
    assert db_sync.execute(select(Collection)).scalars().all() == [made]
    assert _members(db_sync, made.id) == {result.image_id}


def test_a_copy_of_a_picture_already_in_the_library_joins_the_collection(
    importer, layout, db_sync,
):
    import_root, _ = layout
    first = import_root / "Alice" / "c.jpg"
    _jpeg(first, color=(200, 10, 10))
    original = importer.import_one(first)
    again = import_root / "collections" / "Refs" / "c.jpg"
    _jpeg(again, color=(200, 10, 10))
    result = importer.import_one(again)
    assert result.status == "skipped"
    assert result.image_id == original.image_id
    refs = db_sync.execute(select(Collection).where(Collection.name == "Refs")).scalar_one()
    assert _members(db_sync, refs.id) == {original.image_id}
    # The picture keeps the artist it already had.
    assert db_sync.get(ImageRecord, original.image_id).artist_id is not None


def test_a_file_loose_in_collections_gets_no_collection_and_no_artist(importer, layout, db_sync):
    import_root, content_root = layout
    src = import_root / "collections" / "d.jpg"
    _jpeg(src, color=(5, 90, 160))
    result = importer.import_one(src)
    rec = db_sync.get(ImageRecord, result.image_id)
    assert rec.artist_id is None
    assert Path(rec.path).parent == content_root / "_collections"
    assert db_sync.execute(select(Collection)).first() is None
