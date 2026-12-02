"""Queue routing — the long one-shot maintenance tasks run on a dedicated
`maintenance_long` lane so a 30-min backup or a multi-chunk audit can't starve
the quick recovery sweeps / vacuum on the concurrency-1 `maintenance` lane."""
import pytest

from backend.app.celery_app import celery


def test_long_one_shots_route_to_maintenance_long():
    routes = celery.conf.task_routes
    for prefix in (
        "backend.app.tasks.backup.*",
        "backend.app.tasks.admin.*",
        "backend.app.tasks.library_audit.*",
    ):
        assert routes[prefix]["queue"] == "maintenance_long"


def test_quick_maintenance_stays_on_maintenance():
    routes = celery.conf.task_routes
    assert routes["backend.app.tasks.maintenance.*"]["queue"] == "maintenance"


@pytest.mark.parametrize(("name", "queue"), [
    # Rows once recorded on the wrong lane:
    ("backend.app.tasks.translation.translate_posts", "maintenance_long"),
    ("backend.app.tasks.gpu_queue.enqueue_gpu_backfill", "maintenance"),
    ("backend.app.tasks.maintenance.backfill_phash", "maintenance_long"),
    ("backend.app.tasks.maintenance.verify_integrity", "maintenance_long"),
    ("backend.app.tasks.admin.normalize_tags_task", "maintenance_long"),
    ("backend.app.tasks.backup.backup_db_task", "maintenance_long"),
    ("backend.app.tasks.maintenance.vacuum_analyze", "maintenance"),
    ("backend.app.tasks.not_routed.anything", "default"),
])
def test_task_run_records_the_queue_the_router_sends_to(name, queue):
    """TaskRun.queue comes from the router, not a copy of task_routes:
    the stall sweep's per-queue thresholds and the System activity filters both
    key off it."""
    from backend.app.celery_signals import _queue_for

    class _T:
        pass

    t = _T()
    t.name = name
    t.app = celery
    assert _queue_for(t) == queue


def test_no_task_outlives_its_stall_threshold():
    """A task still allowed to be running must never be failed 'RecoverySweep'.
    Every task needs a wall-clock limit for that to hold, so the
    app sets a default, and each run's stall window comes from its own task."""
    from backend.app.tasks.maintenance import stall_minutes

    assert celery.conf.task_time_limit, "no default limit: a wedged task holds its slot"
    assert celery.conf.task_soft_time_limit < celery.conf.task_time_limit

    celery.loader.import_default_modules()
    checked = 0
    too_short = []
    for name, task in sorted(celery.tasks.items()):
        if name.startswith("celery."):
            continue
        limit = getattr(task, "time_limit", None) or celery.conf.task_time_limit
        checked += 1
        if limit / 60 >= stall_minutes(name):
            too_short.append(f"{name}: limit {limit / 60:.0f} min, sweep {stall_minutes(name)} min")
    assert checked > 20, "the task registry did not load — this guard checked nothing"
    assert not too_short, "\n".join(too_short)


def test_backfill_phash_runs_on_the_long_lane():
    """It lives in maintenance.py, so the quick-lane glob matches it too —
    the router must pick the exact name. A 35-minute rehash on the scheduler
    lane blocked the minute ticks behind it (2026-09-24)."""
    route = celery.amqp.router.route(
        {}, "backend.app.tasks.maintenance.backfill_phash",
    )
    assert route["queue"].name == "maintenance_long"
    quick = celery.amqp.router.route(
        {}, "backend.app.tasks.maintenance.recover_stalled_task_runs",
    )
    assert quick["queue"].name == "maintenance"
