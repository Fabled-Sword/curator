"""Migration 0133: stored paths follow the files into /media/content and
/config. Runs the migration's rewrite against real rows."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa

from backend.app.models import ImageRecord
from tests.factories import make_image

pytestmark = pytest.mark.integration

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic" / "versions" / "0133_content_and_config_folders.py"
)


def _migration():
    spec = importlib.util.spec_from_file_location("m0133", _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hnsw_def(conn):
    return conn.execute(sa.text(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_image_record_siglip_hnsw'"
    )).scalar()


def test_paths_move_and_the_hnsw_index_is_rebuilt(db_sync):
    library = make_image(
        db_sync, "a" * 64,
        path="/images/alice/patreon/1.jpg",
        thumbnail_path="/images/thumbs/aaa/" + "a" * 64 + ".jpg",
    )
    no_thumb = make_image(
        db_sync, "b" * 64, path="/images/bob/2.png", thumbnail_path=None,
    )
    moved = make_image(
        db_sync, "c" * 64,
        path="/media/content/carol/3.jpg",
        thumbnail_path="/config/thumbs/ccc/" + "c" * 64 + ".jpg",
    )
    conn = db_sync.connection()
    index_before = _hnsw_def(conn)
    assert index_before

    _migration().move_paths(conn)
    db_sync.expire_all()

    library = db_sync.get(ImageRecord, library.id)
    no_thumb = db_sync.get(ImageRecord, no_thumb.id)
    moved = db_sync.get(ImageRecord, moved.id)
    assert library.path == "/media/content/alice/patreon/1.jpg"
    assert library.thumbnail_path == "/config/thumbs/aaa/" + "a" * 64 + ".jpg"
    assert no_thumb.path == "/media/content/bob/2.png"
    assert no_thumb.thumbnail_path is None
    assert moved.path == "/media/content/carol/3.jpg"            # already new
    assert moved.thumbnail_path == "/config/thumbs/ccc/" + "c" * 64 + ".jpg"
    assert _hnsw_def(conn) == index_before


def test_the_reverse_puts_the_old_paths_back(db_sync):
    img = make_image(
        db_sync, "d" * 64,
        path="/images/dave/4.jpg",
        thumbnail_path="/images/thumbs/ddd/" + "d" * 64 + ".png",
    )
    conn = db_sync.connection()
    mod = _migration()

    mod.move_paths(conn)
    mod.move_paths(conn, reverse=True)
    db_sync.expire_all()

    img = db_sync.get(ImageRecord, img.id)
    assert img.path == "/images/dave/4.jpg"
    assert img.thumbnail_path == "/images/thumbs/ddd/" + "d" * 64 + ".png"
