"""Removing imported files from the import folder after the waiting period:
only files Curator has finished with, unchanged since, and never one the
library lives at."""

import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from backend.app.models import ImageRecord, ImportBatch, ImportSettings, ImportTask
from backend.app.services.import_cleanup import clean_import_folder
from backend.app.tasks.scan import scheduled_import_cleanup
from backend.app.utils.sidecar import import_fingerprint

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
OLD = NOW - timedelta(days=8)
NEW = NOW - timedelta(days=2)


@pytest.fixture
def folder(db_sync, tmp_path):
    root = tmp_path / "handoff"
    root.mkdir()
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    settings.import_scan_path = str(root)
    db_sync.commit()
    return root


@pytest.fixture
def batch(db_sync, folder):
    b = ImportBatch(triggered_by="watch", source_path=str(folder), scan_mode="quick")
    db_sync.add(b)
    db_sync.flush()
    return b


def _file(path, data=b"jpeg", sidecar=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if sidecar:
        (path.parent / f"{path.name}.json").write_text(json.dumps({"id": "1"}), "utf-8")
    return path


def _imported(db_sync, batch, path, *, status="complete", finished=OLD, task_type="media"):
    db_sync.add(ImportTask(
        batch_id=batch.id, source_path=str(path), task_type=task_type,
        status=status, finished_at=finished, fingerprint=import_fingerprint(path),
    ))
    db_sync.commit()


def test_a_file_imported_long_enough_ago_goes_with_its_sidecar(db_sync, folder, batch):
    media = _file(folder / "artist" / "patreon" / "post" / "01_a.jpg")
    _imported(db_sync, batch, media)

    preview = clean_import_folder(db_sync, folder, days=7, now=NOW)
    assert (preview["files"], preview["sidecars"]) == (1, 1)
    assert media.exists()

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["sidecars"]) == (1, 1)
    assert not media.exists()
    assert not (media.parent / "01_a.jpg.json").exists()
    assert done["top"] == [{"folder": "artist", "files": 1}]


def test_a_file_imported_inside_the_waiting_period_stays(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media, finished=NEW)

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["recent"]) == (0, 1)
    assert media.exists()


@pytest.mark.parametrize("status", ["failed", "pending", "queued", "processing"])
def test_a_file_not_finished_importing_stays(db_sync, folder, batch, status):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media, status=status)

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["waiting"]) == (0, 1)
    assert media.exists()


def test_a_skipped_duplicate_goes(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media, status="skipped")

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert done["files"] == 1
    assert not media.exists()


def test_only_the_newest_import_of_a_path_counts(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media)
    _imported(db_sync, batch, media, status="failed")

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["waiting"]) == (0, 1)
    assert media.exists()


def test_a_sidecar_rewritten_since_the_import_keeps_the_file(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media)
    sidecar = media.parent / "a.jpg.json"
    later = time.time() + 60
    sidecar.write_text(json.dumps({"id": "1", "title": "Fixed"}), "utf-8")
    os.utime(sidecar, (later, later))

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["changed"]) == (0, 1)
    assert media.exists()


def test_a_post_record_goes_by_the_same_rule(db_sync, folder, batch):
    record = _file(folder / "artist" / "patreon" / "post" / "_post.json",
                   data=b'{"id": "1"}', sidecar=False)
    _imported(db_sync, batch, record, task_type="post")

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["records"], done["files"]) == (1, 0)
    assert not record.exists()


def test_a_post_wide_sidecar_is_not_taken_with_one_file(db_sync, folder, batch):
    # gallery-dl names a post's sidecar after the file without its NN_ prefix;
    # it can describe more than the one file, so it stays.
    media = _file(folder / "artist" / "01_a.jpg", sidecar=False)
    shared = folder / "artist" / "a.json"
    shared.write_text("{}", "utf-8")
    _imported(db_sync, batch, media)

    clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert not media.exists()
    assert shared.exists()


def test_a_file_an_image_lives_at_stays(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    db_sync.add(ImageRecord(
        path=str(media), sha256="cleanup-in-use".ljust(64, "x"),
        size_bytes=4, mime="image/jpeg",
        width=256, height=256, origin="downloaded", integrity_status="ok",
    ))
    _imported(db_sync, batch, media)

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert (done["files"], done["in_use"]) == (0, 1)
    assert media.exists()


def test_emptied_folders_go_once_untouched_for_a_day(db_sync, folder, batch):
    media = _file(folder / "artist" / "patreon" / "post" / "a.jpg")
    _imported(db_sync, batch, media)
    fresh = folder / "other" / "just-made"
    fresh.mkdir(parents=True)
    clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)
    old = time.time() - 2 * 86400
    for d in (media.parent, media.parent.parent, media.parent.parent.parent):
        os.utime(d, (old, old))

    done = clean_import_folder(db_sync, folder, days=7, dry_run=False, now=NOW)

    assert done["folders"] == 3
    assert not (folder / "artist").exists()
    assert fresh.exists()
    assert folder.exists()


def test_the_daily_pass_does_nothing_while_switched_off(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media, finished=datetime.now(UTC) - timedelta(days=30))
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    settings.import_cleanup_enabled = False
    db_sync.commit()

    assert scheduled_import_cleanup.run() == {"skipped": "removing imported files is off"}
    assert media.exists()


def test_the_daily_pass_removes_and_records_by_default(db_sync, folder, batch):
    media = _file(folder / "artist" / "a.jpg")
    _imported(db_sync, batch, media, finished=datetime.now(UTC) - timedelta(days=30))

    # On by default.
    result = scheduled_import_cleanup.run()

    assert result["files"] == 1
    assert not media.exists()
    db_sync.expire_all()
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    assert settings.import_cleanup_last_removed == 1
    assert settings.import_cleanup_last_at is not None
