"""A file the worker finishes while the scan is still handing out the rest of
its batch keeps the status the worker wrote."""

import pytest
from PIL import Image
from sqlalchemy import select, update

from backend.app.models import ImportSettings, ImportTask
from backend.app.tasks import import_file
from backend.app.tasks.scan import scan_directory

pytestmark = pytest.mark.integration


def _img(path, shade):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), (shade, 120, 80)).save(path, "JPEG")


def test_a_file_finished_during_the_enqueue_stays_finished(db_sync, tmp_path, monkeypatch):
    import_root = tmp_path / "import"
    settings = db_sync.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    settings.import_scan_path = str(import_root)
    db_sync.commit()
    for n in range(3):
        _img(import_root / "Racer" / f"p{n}.jpg", 40 * n)

    # The worker runs in its own session and commits as soon as it is handed
    # a file, before the scan has handed out the next one.
    def finish_at_once(task_id, task_type):
        db_sync.execute(
            update(ImportTask).where(ImportTask.id == task_id).values(status="complete")
        )
        db_sync.commit()

    monkeypatch.setattr(import_file, "enqueue_import", finish_at_once)
    batch_id = scan_directory.run(triggered_by="manual", mode="quick")

    db_sync.expire_all()
    statuses = db_sync.execute(
        select(ImportTask.status).where(ImportTask.batch_id == batch_id)
    ).scalars().all()
    assert sorted(statuses) == ["complete", "complete", "complete"]
