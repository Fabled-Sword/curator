import pytest

from backend.app.celery_app import celery

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def eager():
    celery.conf.task_always_eager = True
    yield
    celery.conf.task_always_eager = False


@pytest.mark.asyncio
async def test_trigger_thumbnail_backfill_queues_the_scan(client, monkeypatch):
    """The scan takes minutes on a large library, so the request queues it and
    returns the task id the card polls for counts."""
    from backend.app.tasks import thumbnail

    class _Queued:
        id = "task-123"

    monkeypatch.setattr(thumbnail.backfill_thumbnails, "delay", lambda: _Queued())
    r = await client.post("/api/thumbnails/backfill")
    assert r.status_code == 202
    assert await r.get_json() == {"task_id": "task-123", "status": "queued"}


def test_thumbnail_backfill_task_returns_counts(db_sync):
    """The task's result is what the card shows once the poll sees it ready."""
    from backend.app.tasks.thumbnail import backfill_thumbnails

    counts = backfill_thumbnails.apply().get()
    assert set(counts) == {"scanned", "enqueued", "ok", "regenerated"}
    for key in ("scanned", "enqueued", "ok", "regenerated"):
        assert isinstance(counts[key], int)
