"""An import finds the artist it already has under another spelling: an
alias, the same name folded, the name the sidecar gives, or the post the
sidecar names. A new artist is made only when none of these match."""

import json
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from backend.app.models import Artist, ArtistAlias, ImageRecord, ImportSettings, Post
from backend.app.services.importer import Importer
from backend.app.services.thumbnailer import Thumbnailer

pytestmark = pytest.mark.integration


@pytest.fixture
def layout(tmp_path):
    import_root = tmp_path / "import"
    content_root = tmp_path / "images"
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


def _file(path: Path, orient: str = "v", sidecar: dict | None = None) -> Path:
    """A half-black, half-white picture, split down the middle ("v") or
    across it ("h"): two orientations are two pictures at phash_threshold 0,
    where solid colours would be one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("L", (800, 600), 0)
    if orient == "v":
        im.paste(255, (400, 0, 800, 600))
    else:
        im.paste(255, (0, 300, 800, 600))
    im.convert("RGB").save(path, "JPEG")
    if sidecar is not None:
        Path(str(path) + ".json").write_text(json.dumps(sidecar), "utf-8")
    return path


def _artist(db, name, slug):
    a = Artist(name=name, slug=slug)
    db.add(a)
    db.flush()
    return a


def _artist_of(importer, result) -> Artist:
    rec = importer.session.get(ImageRecord, result.image_id)
    return importer.session.get(Artist, rec.artist_id)


def test_an_alias_names_the_artist(importer, layout, db_sync):
    wrenfield = _artist(db_sync, "Wrenfield", "wrenfield")
    db_sync.add(ArtistAlias(key="wrenfieldart", artist_id=wrenfield.id, name="wrenfieldart"))
    db_sync.flush()
    result = importer.import_one(_file(layout[0] / "wrenfieldart" / "a.jpg"))
    assert _artist_of(importer, result).id == wrenfield.id


def test_the_same_name_spelled_another_way_is_the_same_artist(importer, layout, db_sync):
    kasuga = _artist(db_sync, "KasugaMinori", "kasugaminori")
    result = importer.import_one(_file(layout[0] / "KASUGA MINORI" / "a.jpg"))
    assert _artist_of(importer, result).id == kasuga.id
    assert db_sync.execute(
        select(Artist).where(Artist.slug == "kasuga-minori")
    ).scalar_one_or_none() is None


def test_the_name_the_sidecar_gives_names_the_artist(importer, layout, db_sync):
    wrenfield = _artist(db_sync, "Wrenfield", "wrenfield")
    path = layout[0] / "wrenfieldart" / "patreon" / "2026-11-01_900_New" / "01_a.jpg"
    result = importer.import_one(_file(path, "v", {
        "category": "patreon", "id": "900", "artist": "Wrenfield",
    }))
    assert _artist_of(importer, result).id == wrenfield.id


def test_a_folder_holding_a_known_post_lands_on_that_posts_artist(importer, layout, db_sync):
    wrenfield = _artist(db_sync, "Wrenfield", "wrenfield")
    db_sync.add(Post(artist_id=wrenfield.id, platform="patreon", external_post_id="555"))
    db_sync.flush()
    importer.settings.phash_threshold = 0
    folder = layout[0] / "wrenfieldart" / "patreon"
    first = importer.import_one(_file(
        folder / "2026-10-01_555_Old" / "01_a.jpg", "v",
        {"category": "patreon", "id": "555"},
    ))
    assert _artist_of(importer, first).id == wrenfield.id
    alias = db_sync.get(ArtistAlias, "wrenfieldart")
    assert alias is not None and alias.artist_id == wrenfield.id

    # The folder's next post is new to Curator; the learned alias files it.
    second = importer.import_one(_file(
        folder / "2026-11-02_556_New" / "01_b.jpg", "h",
        {"category": "patreon", "id": "556"},
    ))
    assert _artist_of(importer, second).id == wrenfield.id
    assert db_sync.execute(
        select(Artist).where(Artist.slug == "wrenfieldart")
    ).scalar_one_or_none() is None


def test_a_name_two_artists_share_makes_a_new_artist(importer, layout, db_sync):
    a = _artist(db_sync, "Ab C", "ab-c")
    b = _artist(db_sync, "ABC", "abc-art")
    result = importer.import_one(_file(layout[0] / "a b c" / "a.jpg"))
    made = _artist_of(importer, result)
    assert made.id not in (a.id, b.id)
    assert made.slug == "a-b-c"


def test_an_unknown_name_makes_a_new_artist(importer, layout, db_sync):
    _artist(db_sync, "Wrenfield", "wrenfield")
    result = importer.import_one(_file(layout[0] / "Someone New" / "a.jpg"))
    assert _artist_of(importer, result).slug == "someone-new"
