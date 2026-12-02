"""The lanes' wait for the schema. web migrates before it serves, and a lane
that starts first reads tables a fresh install doesn't have yet."""

from __future__ import annotations

import os

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from backend.app.scripts import wait_for_schema as w


@pytest.fixture(scope="module")
def script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config("alembic.ini"))


def test_a_fresh_database_is_not_ready(script):
    assert not w.schema_ready(None, script)


def test_the_head_revision_is_ready(script):
    assert w.schema_ready(script.get_current_head(), script)


def test_an_older_revision_waits_for_the_migration(script):
    older = script.get_revision(script.get_current_head()).down_revision
    assert not w.schema_ready(older, script)


def test_a_revision_this_image_does_not_know_is_ready(script):
    """A newer image migrated the database; rolling back to this one must not
    hold its lanes forever."""
    assert w.schema_ready("9999_from_a_newer_image", script)


def test_the_marker_is_held_only_when_nobody_live_holds_it(tmp_path, monkeypatch):
    marker = tmp_path / "fc-migrating"
    monkeypatch.setattr(w, "migrating", lambda: True)
    assert not w.hold_marker(str(marker))
    assert not marker.exists()

    monkeypatch.setattr(w, "migrating", lambda: False)
    assert w.hold_marker(str(marker))
    assert marker.read_text().strip() == str(os.getpid())
    w.release_marker(str(marker))
    assert not marker.exists()


def test_a_marker_someone_else_holds_is_left_alone(tmp_path):
    marker = tmp_path / "fc-migrating"
    marker.write_text("1\n")
    w.release_marker(str(marker))
    assert marker.read_text() == "1\n"
