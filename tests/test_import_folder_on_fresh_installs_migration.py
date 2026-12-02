"""Migration 0159: a fresh install's import folder setting points at
/media/import, the folder the shipped compose files mount."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic" / "versions" / "0159_import_folder_on_fresh_installs.py"
)


def _migration():
    spec = importlib.util.spec_from_file_location("m0159", _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _set(conn, path):
    conn.execute(sa.text("UPDATE import_settings SET import_scan_path = :p"), {"p": path})


def _path(conn):
    return conn.execute(sa.text("SELECT import_scan_path FROM import_settings")).scalar_one()


def test_a_migrated_database_imports_from_media_import(db_sync):
    """The whole chain, as a new install runs it: the row the first migration
    made must end on the folder the compose files mount."""
    assert _path(db_sync.connection()) == "/media/import"


def test_the_first_migrations_default_moves_to_media_import(db_sync):
    conn = db_sync.connection()
    _set(conn, "/import")
    _migration().point_at_media_import(conn, folder_exists=lambda p: False)
    assert _path(conn) == "/media/import"


def test_a_mounted_import_folder_is_kept(db_sync):
    conn = db_sync.connection()
    _set(conn, "/import")
    _migration().point_at_media_import(conn, folder_exists=lambda p: p == "/import")
    assert _path(conn) == "/import"


def test_a_path_set_by_hand_is_left_alone(db_sync):
    conn = db_sync.connection()
    _set(conn, "/srv/inbox")
    _migration().point_at_media_import(conn, folder_exists=lambda p: False)
    assert _path(conn) == "/srv/inbox"
