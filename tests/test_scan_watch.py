"""The watched import folder: a scan every few minutes that waits for a
file's sidecar, leaves no empty batches, and never runs twice at once."""

import json
import os

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.app.models import ImportBatch, ImportSettings, ImportTask
from backend.app.tasks import scan as scan_mod
from backend.app.tasks.scan import scan_directory, watch_import_folder

pytestmark = pytest.mark.integration


def _img(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), (10, 200, 80)).save(path, "JPEG")


def _sidecar(media, **data):
    (media.parent / f"{media.name}.json").write_text(json.dumps(data), "utf-8")


@pytest.fixture
def folder(db_sync, tmp_path):
    root = tmp_path / "handoff"
    root.mkdir()
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    settings.import_scan_path = str(root)
    settings.import_watch_enabled = True
    db_sync.commit()
    return root


def _batches(db_sync) -> int:
    return db_sync.execute(select(func.count()).select_from(ImportBatch)).scalar_one()


def test_an_unwatched_folder_is_left_alone(db_sync, folder):
    settings = db_sync.execute(
        select(ImportSettings).where(ImportSettings.id == 1)
    ).scalar_one()
    settings.import_watch_enabled = False
    db_sync.commit()
    _img(folder / "artist" / "patreon" / "post" / "01_a.jpg")

    result = watch_import_folder.run()

    assert result == {"skipped": "the import folder is not watched"}
    assert _batches(db_sync) == 0


def test_a_file_with_its_sidecar_is_picked_up(db_sync, folder):
    media = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="123", title="A post")

    result = watch_import_folder.run()

    batch = db_sync.get(ImportBatch, result["batch_id"])
    assert batch.triggered_by == "watch"
    paths = db_sync.execute(
        select(ImportTask.source_path).where(ImportTask.batch_id == batch.id)
    ).scalars().all()
    assert paths == [str(media)]


def test_a_file_just_placed_waits_for_its_sidecar(db_sync, folder, monkeypatch):
    media = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    _img(media)

    assert watch_import_folder.run() == {"batch_id": None}
    assert _batches(db_sync) == 0

    # Long enough in place with still no sidecar: it imports without one.
    monkeypatch.setattr(scan_mod, "SIDECAR_SETTLE_SECONDS", 0)
    result = watch_import_folder.run()
    assert result["batch_id"] is not None


def test_a_post_record_is_picked_up_at_once(db_sync, folder):
    record = folder / "artist" / "patreon" / "post" / "_post.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"category": "patreon", "id": "9"}), "utf-8")

    result = watch_import_folder.run()

    task = db_sync.execute(
        select(ImportTask).where(ImportTask.batch_id == result["batch_id"])
    ).scalar_one()
    assert (task.source_path, task.task_type) == (str(record), "post")


def test_a_manual_scan_does_not_wait_for_sidecars(db_sync, folder):
    _img(folder / "drop" / "a.jpg")

    batch_id = scan_directory.run(triggered_by="manual", mode="quick")

    count = db_sync.execute(
        select(func.count()).select_from(ImportTask)
        .where(ImportTask.batch_id == batch_id)
    ).scalar_one()
    assert count == 1


def test_a_pass_with_nothing_new_leaves_no_batch(db_sync, folder):
    media = folder / "artist" / "a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="1")
    first = watch_import_folder.run()["batch_id"]
    db_sync.execute(
        ImportTask.__table__.update()
        .where(ImportTask.batch_id == first)
        .values(status="complete")
    )
    db_sync.commit()

    assert watch_import_folder.run() == {"batch_id": None}
    assert _batches(db_sync) == 1


def _finish(db_sync, batch_id, status="complete"):
    db_sync.execute(
        ImportTask.__table__.update()
        .where(ImportTask.batch_id == batch_id)
        .values(status=status)
    )
    db_sync.commit()


def _touch_later(path):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _queued(db_sync, batch_id):
    return db_sync.execute(
        select(ImportTask.source_path, ImportTask.refresh)
        .where(ImportTask.batch_id == batch_id)
    ).all()


def test_a_rewritten_sidecar_queues_its_file_again_as_a_refresh(db_sync, folder):
    media = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="1", title="First title")
    first = watch_import_folder.run()["batch_id"]
    assert _queued(db_sync, first) == [(str(media), False)]
    _finish(db_sync, first)

    _sidecar(media, category="patreon", id="1", title="Second title")
    _touch_later(media.parent / f"{media.name}.json")
    second = watch_import_folder.run()["batch_id"]

    assert _queued(db_sync, second) == [(str(media), True)]
    _finish(db_sync, second)
    assert watch_import_folder.run() == {"batch_id": None}


def test_a_sidecar_that_arrives_after_its_file_refreshes_it(db_sync, folder, monkeypatch):
    monkeypatch.setattr(scan_mod, "SIDECAR_SETTLE_SECONDS", 0)
    media = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    _img(media)
    first = watch_import_folder.run()["batch_id"]
    _finish(db_sync, first)

    _sidecar(media, category="patreon", id="1", title="Late")
    second = watch_import_folder.run()["batch_id"]

    assert _queued(db_sync, second) == [(str(media), True)]


def test_a_skipped_file_is_read_again_only_when_the_file_changes(db_sync, folder):
    """A subscription check rewrites the sidecars of the posts it revisits.
    That alone leaves a skipped file where it is; new bytes read it again."""
    media = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="1", title="First title")
    _finish(db_sync, watch_import_folder.run()["batch_id"], status="skipped")

    _sidecar(media, category="patreon", id="1", title="First title")
    _touch_later(media.parent / f"{media.name}.json")
    assert watch_import_folder.run() == {"batch_id": None}

    _touch_later(media)
    again = watch_import_folder.run()["batch_id"]
    assert _queued(db_sync, again) == [(str(media), True)]


def test_a_reread_imports_every_skipped_file_again_as_new(db_sync, folder):
    imported = folder / "artist" / "patreon" / "post" / "01_a.jpg"
    skipped = folder / "artist" / "patreon" / "post" / "02_b.jpg"
    for media in (imported, skipped):
        _img(media)
        _sidecar(media, category="patreon", id="1")
    first = watch_import_folder.run()["batch_id"]
    _finish(db_sync, first)
    db_sync.execute(
        ImportTask.__table__.update()
        .where(ImportTask.source_path == str(skipped))
        .values(status="skipped")
    )
    db_sync.commit()

    batch_id = scan_directory.run(triggered_by="manual", mode="reread")

    assert db_sync.get(ImportBatch, batch_id).scan_mode == "reread"
    assert _queued(db_sync, batch_id) == [(str(skipped), False)]


def test_a_rewritten_post_record_is_read_again(db_sync, folder):
    record = folder / "artist" / "patreon" / "post" / "_post.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"category": "patreon", "id": "9"}), "utf-8")
    _finish(db_sync, watch_import_folder.run()["batch_id"])

    record.write_text(json.dumps({"category": "patreon", "id": "9", "title": "New"}), "utf-8")
    _touch_later(record)
    second = watch_import_folder.run()["batch_id"]

    assert _queued(db_sync, second) == [(str(record), True)]


def test_a_path_imported_before_fingerprints_is_not_read_again(db_sync, folder):
    media = folder / "artist" / "a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="1")
    first = watch_import_folder.run()["batch_id"]
    db_sync.execute(
        ImportTask.__table__.update()
        .where(ImportTask.batch_id == first)
        .values(status="complete", fingerprint=None)
    )
    db_sync.commit()

    _sidecar(media, category="patreon", id="1", title="Changed")
    _touch_later(media.parent / f"{media.name}.json")

    assert watch_import_folder.run() == {"batch_id": None}


def test_the_watch_leaves_a_failed_file_for_retry(db_sync, folder):
    media = folder / "artist" / "a.jpg"
    _img(media)
    _sidecar(media, category="patreon", id="1")
    _finish(db_sync, watch_import_folder.run()["batch_id"], status="failed")

    assert watch_import_folder.run() == {"batch_id": None}
    # Scan now still tries it again.
    batch_id = scan_directory.run(triggered_by="manual", mode="quick")
    assert _queued(db_sync, batch_id) == [(str(media), False)]


def test_a_scan_already_running_holds_the_folder(db_sync, folder, _redis_markers):
    _img(folder / "drop" / "a.jpg")
    _redis_markers.set(scan_mod._SCAN_LOCK, 1, nx=True, ex=60)

    assert scan_directory.run(triggered_by="manual", mode="quick") is None
    assert _batches(db_sync) == 0

    _redis_markers.delete(scan_mod._SCAN_LOCK)
    assert scan_directory.run(triggered_by="manual", mode="quick") is not None
    assert _redis_markers.get(scan_mod._SCAN_LOCK) is None
