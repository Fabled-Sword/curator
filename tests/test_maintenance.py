"""Unit tests for the maintenance tasks. Eager-mode Celery so the task
function runs synchronously inside the same DB transaction as the test.
"""

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.celery_app import celery
from backend.app.models import ImportBatch, ImportTask

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def eager():
    celery.conf.task_always_eager = True
    yield
    celery.conf.task_always_eager = False


def _make_batch(session) -> int:
    batch = ImportBatch(triggered_by="manual", source_path="/import", scan_mode="quick")
    session.add(batch)
    session.flush()
    return batch.id


def test_cleanup_orphaned_temp_files_removes_stale_only(db_sync, tmp_path, monkeypatch):
    import os

    from backend.app.models import ImageRecord, PostAttachment
    from backend.app.tasks import maintenance as m

    monkeypatch.setattr(m, "CONTENT_ROOT", tmp_path)
    old = datetime.now(UTC).timestamp() - 8 * 3600     # older than the 6h guard

    def staged(rel: str, *, aged: bool = True):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        if aged:
            os.utime(p, (old, old))
        return p

    stale = staged("artist/img.jpg.part")                 # killed download → orphan
    mega = staged("artist/.megatmp.AbCd123")              # abandoned megatools stage
    fresh = staged("in_progress.jpg.partial", aged=False)  # active download → keep
    keep = tmp_path / "real.jpg"                          # a real image → keep
    keep.write_bytes(b"x")
    # Staging-named files a library row points at are library content.
    attached = staged("attachments/ab/abc.part")
    imaged = staged("artist/video.mp4.part")
    db_sync.add(PostAttachment(
        post_id=None, artist_id=None, sha256="tempsweep-att".ljust(64, "x"),
        path=str(attached), original_filename="film.mp4.part", ext=".part",
        size_bytes=1,
    ))
    db_sync.add(ImageRecord(
        path=str(imaged), sha256="tempsweep-img".ljust(64, "x"), size_bytes=1,
        mime="video/mp4", width=1, height=1, origin="downloaded",
        integrity_status="ok",
    ))
    db_sync.commit()

    assert m.cleanup_orphaned_temp_files() == 2
    assert not stale.exists()
    assert not mega.exists()
    assert fresh.exists()
    assert keep.exists()
    assert attached.exists()
    assert imaged.exists()


def test_recover_interrupted_only_old(db_sync, monkeypatch):
    batch_id = _make_batch(db_sync)
    now = datetime.now(UTC)

    # "Fresh" sits well inside the media import's stall window (its hard
    # limit plus a buffer); "stale" is far past any window.
    fresh = ImportTask(
        batch_id=batch_id, source_path="/import/a.jpg", task_type="media",
        status="processing", started_at=now - timedelta(seconds=30),
    )
    stale = ImportTask(
        batch_id=batch_id, source_path="/import/b.jpg", task_type="media",
        status="processing", started_at=now - timedelta(hours=2),
    )
    db_sync.add_all([fresh, stale])
    db_sync.commit()

    # Isolate the recover task: under eager Celery, the real
    # import_media_file.delay() would run inline against the nonexistent
    # /import/b.jpg and flip the just-requeued row 'queued' -> 'skipped'.
    from backend.app.tasks import import_file

    dispatched: list[int] = []
    monkeypatch.setattr(
        import_file.import_media_file, "delay", dispatched.append
    )

    from backend.app.tasks.maintenance import recover_interrupted_tasks
    recovered = recover_interrupted_tasks.apply().get()
    assert recovered == 1

    db_sync.refresh(fresh)
    db_sync.refresh(stale)
    assert fresh.status == "processing"
    assert stale.status == "queued"
    assert stale.started_at is None
    assert dispatched == [stale.id]


def test_recover_interrupted_sweeps_pending_orphans_to_failed(db_sync, monkeypatch):
    """A scan that creates ImportTask rows but crashes before the second
    pass (transition to 'queued' + .delay()) leaves rows orphaned at
    status='pending'. The sweep flips them to 'failed' so the operator
    can drain via /api/import/retry-failed without thundering-herding.
    Banked 2026-05-25 after operator hit 5490 stuck pending rows.
    """
    from backend.app.tasks import import_file
    from backend.app.tasks import maintenance as m
    monkeypatch.setattr(import_file.import_media_file, "delay", lambda *_: None)
    # The broker's import queue is empty, so a stale 'queued' row's message is gone.
    monkeypatch.setattr(m, "_import_queue_depth", lambda: 0)

    batch_id = _make_batch(db_sync)
    now = datetime.now(UTC)

    fresh_pending = ImportTask(
        batch_id=batch_id, source_path="/import/fresh.jpg", task_type="media",
        status="pending",
    )
    db_sync.add(fresh_pending)
    db_sync.flush()
    # created_at defaults to now() server-side; fresh row stays untouched.

    # Two stale rows simulating the orphan pile: one 'pending', one
    # 'queued' (scanner crashed AFTER transitioning some rows but
    # before all). Both should sweep.
    stale_pending = ImportTask(
        batch_id=batch_id, source_path="/import/stale1.jpg", task_type="media",
        status="pending",
    )
    stale_queued = ImportTask(
        batch_id=batch_id, source_path="/import/stale2.jpg", task_type="media",
        status="queued",
    )
    db_sync.add_all([stale_pending, stale_queued])
    db_sync.flush()
    # Backdate created_at past the orphan cutoff (30 min).
    from sqlalchemy import update as _upd
    db_sync.execute(
        _upd(ImportTask)
        .where(ImportTask.id.in_([stale_pending.id, stale_queued.id]))
        .values(created_at=now - timedelta(hours=2))
    )
    db_sync.commit()

    from backend.app.tasks.maintenance import recover_interrupted_tasks
    touched = recover_interrupted_tasks.apply().get()
    assert touched == 2

    db_sync.refresh(fresh_pending)
    db_sync.refresh(stale_pending)
    db_sync.refresh(stale_queued)
    assert fresh_pending.status == "pending"  # fresh row untouched
    assert stale_pending.status == "failed"
    assert stale_queued.status == "failed"
    assert "orphan" in (stale_pending.error or "")


def test_a_batch_whose_last_file_is_swept_reads_complete(db_sync, monkeypatch):
    """The worker that finishes a batch's last file closes the batch. When
    the sweep fails that last file instead, the sweep closes it."""
    from sqlalchemy import update as _upd

    from backend.app.tasks import maintenance as m
    from backend.app.tasks.maintenance import recover_interrupted_tasks

    monkeypatch.setattr(m, "_import_queue_depth", lambda: 0)
    batch_id = _make_batch(db_sync)
    done = ImportTask(batch_id=batch_id, source_path="/import/done.jpg",
                      task_type="media", status="complete")
    stranded = ImportTask(batch_id=batch_id, source_path="/import/stranded.jpg",
                          task_type="media", status="queued")
    busy_batch = _make_batch(db_sync)
    waiting = ImportTask(batch_id=busy_batch, source_path="/import/waiting.jpg",
                         task_type="media", status="pending")
    db_sync.add_all([done, stranded, waiting])
    db_sync.flush()
    db_sync.execute(
        _upd(ImportTask).where(ImportTask.id == stranded.id)
        .values(created_at=datetime.now(UTC) - timedelta(hours=2))
    )
    db_sync.commit()

    recover_interrupted_tasks.apply().get()

    db_sync.expire_all()
    assert db_sync.get(ImportTask, stranded.id).status == "failed"
    swept = db_sync.get(ImportBatch, batch_id)
    assert swept.status == "complete" and swept.finished_at is not None
    assert db_sync.get(ImportBatch, busy_batch).status == "running"


@pytest.mark.parametrize("depth", [7, None])
def test_recover_interrupted_keeps_queued_rows_while_the_import_queue_holds_work(
    db_sync, monkeypatch, depth,
):
    """A queued row in a batch bigger than half an hour of work is waiting its
    turn, not orphaned: while the import queue holds messages (or can't be
    read), only never-enqueued 'pending' rows are swept."""
    from sqlalchemy import update as _upd

    from backend.app.tasks import maintenance as m

    monkeypatch.setattr(m, "_import_queue_depth", lambda: depth)
    batch_id = _make_batch(db_sync)
    waiting = ImportTask(
        batch_id=batch_id, source_path="/import/waiting.jpg", task_type="media",
        status="queued",
    )
    never_sent = ImportTask(
        batch_id=batch_id, source_path="/import/never.jpg", task_type="media",
        status="pending",
    )
    db_sync.add_all([waiting, never_sent])
    db_sync.flush()
    db_sync.execute(
        _upd(ImportTask).where(ImportTask.id.in_([waiting.id, never_sent.id]))
        .values(created_at=datetime.now(UTC) - timedelta(hours=2))
    )
    db_sync.commit()

    assert m.recover_interrupted_tasks.apply().get() == 1
    db_sync.refresh(waiting)
    db_sync.refresh(never_sent)
    assert waiting.status == "queued"
    assert never_sent.status == "failed"


def test_recover_interrupted_handles_both_stuck_and_orphans(db_sync, monkeypatch):
    """One sweep tick handles both 'processing' crashes AND
    'pending'/'queued' orphans in a single pass."""
    from backend.app.tasks import import_file
    dispatched: list[int] = []
    monkeypatch.setattr(
        import_file.import_media_file, "delay", dispatched.append
    )

    batch_id = _make_batch(db_sync)
    now = datetime.now(UTC)

    stuck = ImportTask(
        batch_id=batch_id, source_path="/import/stuck.jpg", task_type="media",
        status="processing", started_at=now - timedelta(hours=2),
    )
    orphan = ImportTask(
        batch_id=batch_id, source_path="/import/orphan.jpg", task_type="media",
        status="pending",
    )
    db_sync.add_all([stuck, orphan])
    db_sync.flush()
    from sqlalchemy import update as _upd
    db_sync.execute(
        _upd(ImportTask).where(ImportTask.id == orphan.id)
        .values(created_at=now - timedelta(hours=2))
    )
    db_sync.commit()

    from backend.app.tasks.maintenance import recover_interrupted_tasks
    touched = recover_interrupted_tasks.apply().get()
    assert touched == 2

    db_sync.refresh(stuck)
    db_sync.refresh(orphan)
    assert stuck.status == "queued"
    assert orphan.status == "failed"
    assert dispatched == [stuck.id]  # stuck rows re-enqueue; orphans don't


def test_recover_interrupted_poison_pill_caps_at_max(db_sync, monkeypatch):
    """A stuck row that's already been recovered MAX_RECOVERY_ATTEMPTS-1
    times is marked 'failed' (with a diagnostic) instead of re-queued —
    the circuit breaker against an input that hard-crashes the worker
    every run."""
    from backend.app.tasks import import_file
    from backend.app.tasks.maintenance import (
        MAX_RECOVERY_ATTEMPTS,
        recover_interrupted_tasks,
    )
    dispatched: list[int] = []
    monkeypatch.setattr(
        import_file.import_media_file, "delay", dispatched.append
    )

    batch_id = _make_batch(db_sync)
    now = datetime.now(UTC)

    # At the cap already (recovered MAX-1 times) → fail, don't re-queue.
    poison = ImportTask(
        batch_id=batch_id, source_path="/import/poison.jpg", task_type="media",
        status="processing", started_at=now - timedelta(hours=2),
        recovery_count=MAX_RECOVERY_ATTEMPTS - 1,
    )
    # One recovery short of the cap → re-queue + increment.
    recoverable = ImportTask(
        batch_id=batch_id, source_path="/import/ok.jpg", task_type="media",
        status="processing", started_at=now - timedelta(hours=2),
        recovery_count=MAX_RECOVERY_ATTEMPTS - 2,
    )
    db_sync.add_all([poison, recoverable])
    db_sync.commit()

    touched = recover_interrupted_tasks.apply().get()
    assert touched == 2  # one failed + one re-queued

    db_sync.refresh(poison)
    db_sync.refresh(recoverable)
    assert poison.status == "failed"
    assert "corrupt or" in (poison.error or "")
    assert recoverable.status == "queued"
    assert recoverable.recovery_count == MAX_RECOVERY_ATTEMPTS - 1
    # Only the recoverable row re-enqueues; the poison pill does not.
    assert dispatched == [recoverable.id]


def test_cleanup_old_deletes_finished_old(db_sync):
    batch_id = _make_batch(db_sync)
    now = datetime.now(UTC)

    old_complete = ImportTask(
        batch_id=batch_id, source_path="/import/a.jpg", task_type="media",
        status="complete", finished_at=now - timedelta(days=10),
    )
    recent_complete = ImportTask(
        batch_id=batch_id, source_path="/import/b.jpg", task_type="media",
        status="complete", finished_at=now - timedelta(days=2),
    )
    old_pending = ImportTask(
        batch_id=batch_id, source_path="/import/c.jpg", task_type="media",
        status="pending",
    )
    db_sync.add_all([old_complete, recent_complete, old_pending])
    db_sync.commit()

    from backend.app.tasks.maintenance import cleanup_old_tasks
    deleted = cleanup_old_tasks.apply().get()
    assert deleted == 1

    remaining = {t.source_path for t in db_sync.query(ImportTask).all()}
    assert remaining == {"/import/b.jpg", "/import/c.jpg"}


# --- task_run sweep + retention -----------------------------------


def _make_task_run(db_sync, *, status, started_at, finished_at=None,
                   error_type=None, queue="default",
                   task_name="backend.app.tasks.fake.t", args_summary=None):
    from backend.app.models import TaskRun
    row = TaskRun(
        celery_task_id="x",
        queue=queue,
        task_name=task_name,
        target_id=1,
        started_at=started_at,
        finished_at=finished_at,
        duration_ms=1000 if finished_at else None,
        status=status,
        error_type=error_type,
        error_message="x" if status in ("error", "timeout") else None,
        args_summary=args_summary,
    )
    db_sync.add(row)
    db_sync.flush()
    return row.id


def test_recover_stalled_task_runs_flips_old_running_to_error(db_sync):
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import recover_stalled_task_runs, stall_minutes

    now = datetime.now(UTC)
    window = stall_minutes("backend.app.tasks.fake.t")
    stale_id = _make_task_run(
        db_sync, status="running", started_at=now - timedelta(minutes=window + 1),
    )
    db_sync.commit()

    recovered = recover_stalled_task_runs.apply().get()
    assert recovered == 1

    db_sync.expire_all()
    status = db_sync.execute(
        select(TaskRun.status).where(TaskRun.id == stale_id)
    ).scalar_one()
    error_type = db_sync.execute(
        select(TaskRun.error_type).where(TaskRun.id == stale_id)
    ).scalar_one()
    assert status == "error"
    assert error_type == "RecoverySweep"


def test_recover_stalled_task_runs_skips_fresh_running(db_sync):
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import recover_stalled_task_runs

    now = datetime.now(UTC)
    fresh_id = _make_task_run(
        db_sync, status="running", started_at=now - timedelta(seconds=30),
    )
    db_sync.commit()

    recovered = recover_stalled_task_runs.apply().get()
    assert recovered == 0

    db_sync.expire_all()
    status = db_sync.execute(
        select(TaskRun.status).where(TaskRun.id == fresh_id)
    ).scalar_one()
    assert status == "running"


@pytest.mark.parametrize("task_name", [
    "backend.app.tasks.ml.embed_image",
    "backend.app.tasks.import_file.import_media_file",
    "backend.app.tasks.import_file.import_archive_file",
    "backend.app.tasks.thumbnail.backfill_thumbnails",
])
def test_recover_stalled_task_runs_waits_out_each_tasks_own_limit(db_sync, task_name):
    """A run inside its task's hard limit is still allowed to be working and
    survives; one past the limit plus the buffer was killed and is flagged.
    The window follows the task's own limit, whatever queue the row records."""
    from sqlalchemy import select

    from backend.app.celery_app import celery
    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import recover_stalled_task_runs, stall_minutes

    celery.loader.import_default_modules()
    limit_minutes = celery.tasks[task_name].time_limit / 60
    now = datetime.now(UTC)
    working_id = _make_task_run(
        db_sync, status="running", queue="default", task_name=task_name,
        started_at=now - timedelta(minutes=limit_minutes - 1),
    )
    killed_id = _make_task_run(
        db_sync, status="running", queue="default", task_name=task_name,
        started_at=now - timedelta(minutes=stall_minutes(task_name) + 1),
    )
    db_sync.commit()

    assert recover_stalled_task_runs.apply().get() == 1

    db_sync.expire_all()
    def _status(_id):
        return db_sync.execute(
            select(TaskRun.status).where(TaskRun.id == _id)
        ).scalar_one()
    assert _status(working_id) == "running"
    assert _status(killed_id) == "error"


def test_prune_task_runs_deletes_ok_older_than_24h(db_sync):
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    old_id = _make_task_run(
        db_sync, status="ok",
        started_at=now - timedelta(hours=30),
        finished_at=now - timedelta(hours=29),
    )
    recent_id = _make_task_run(
        db_sync, status="ok",
        started_at=now - timedelta(hours=2),
        finished_at=now - timedelta(hours=1),
    )
    db_sync.commit()

    result = prune_task_runs.apply().get()
    assert result["ok_deleted"] == 1

    db_sync.expire_all()
    surviving_ids = set(db_sync.execute(
        select(TaskRun.id).where(TaskRun.id.in_([old_id, recent_id]))
    ).scalars().all())
    assert surviving_ids == {recent_id}


def test_prune_task_runs_deletes_failures_older_than_7d(db_sync):
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    old_id = _make_task_run(
        db_sync, status="error", error_type="OldError",
        started_at=now - timedelta(days=10),
        finished_at=now - timedelta(days=9),
    )
    # A later run of the same task, so the old failure is not its newest row
    # (the newest is kept for beat — see the test below).
    _make_task_run(
        db_sync, status="ok",
        started_at=now - timedelta(hours=2), finished_at=now - timedelta(hours=1),
    )
    db_sync.commit()

    result = prune_task_runs.apply().get()
    assert result["failures_deleted"] >= 1

    db_sync.expire_all()
    surviving = db_sync.execute(
        select(TaskRun.id).where(TaskRun.id == old_id)
    ).scalar_one_or_none()
    assert surviving is None


def test_prune_task_runs_keeps_each_tasks_newest_row_however_old(db_sync):
    """Beat reads a job's last run from task_run. A weekly job's only
    row is older than the 24h ok-retention, and pruning it would make beat
    think the job never ran and fire it on every restart."""
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    weekly = "backend.app.tasks.fake.weekly"
    older = _make_task_run(
        db_sync, status="ok", task_name=weekly,
        started_at=now - timedelta(days=14), finished_at=now - timedelta(days=14),
    )
    newest = _make_task_run(
        db_sync, status="ok", task_name=weekly,
        started_at=now - timedelta(days=7), finished_at=now - timedelta(days=7),
    )
    db_sync.commit()

    prune_task_runs.apply().get()

    db_sync.expire_all()
    surviving = set(db_sync.execute(
        select(TaskRun.id).where(TaskRun.task_name == weekly)
    ).scalars().all())
    assert surviving == {newest}
    assert older not in surviving


def test_prune_task_runs_keeps_the_newest_row_of_each_scheduled_jobs_args(db_sync):
    """Beat tells the GPU backfill's entries apart by args. The daily embed
    run's only row must survive the newer hourly ccip rows of the same task,
    or beat reads the embed job as never run."""
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    task = "backend.app.tasks.gpu_queue.enqueue_gpu_backfill"

    def run(args, hours_ago):
        at = now - timedelta(hours=hours_ago)
        return _make_task_run(
            db_sync, status="ok", task_name=task, args_summary=args,
            started_at=at, finished_at=at,
        )

    embed = run("['embed']", 40)
    old_ccip = run("['ccip']", 30)
    new_ccip = run("['ccip']", 1)
    db_sync.commit()

    prune_task_runs.apply().get()

    db_sync.expire_all()
    surviving = set(db_sync.execute(
        select(TaskRun.id).where(TaskRun.task_name == task)
    ).scalars().all())
    assert surviving == {embed, new_ccip}
    assert old_ccip not in surviving


def test_prune_task_runs_lets_a_scheduled_passes_later_chunks_age_out(db_sync):
    """Only the args a beat entry sends name a job. The integrity pass's later
    chunks carry their cursor as args; keeping the newest row of each would keep
    a row for every chunk ever run."""
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    task = "backend.app.tasks.maintenance.verify_integrity"

    def run(args, hours_ago):
        at = now - timedelta(hours=hours_ago)
        return _make_task_run(
            db_sync, status="ok", task_name=task, args_summary=args,
            started_at=at, finished_at=at,
        )

    start = run("[]", 40)
    old_chunk = run("[5000]", 39)
    newest_chunk = run("[9000]", 38)
    db_sync.commit()

    prune_task_runs.apply().get()

    db_sync.expire_all()
    surviving = set(db_sync.execute(
        select(TaskRun.id).where(TaskRun.task_name == task)
    ).scalars().all())
    assert surviving == {start, newest_chunk}
    assert old_chunk not in surviving


def test_prune_task_runs_keeps_recent_failures(db_sync):
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    recent_id = _make_task_run(
        db_sync, status="error", error_type="RecentError",
        started_at=now - timedelta(days=6),
        finished_at=now - timedelta(days=5),
    )
    db_sync.commit()

    prune_task_runs.apply().get()

    db_sync.expire_all()
    surviving = db_sync.execute(
        select(TaskRun.id).where(TaskRun.id == recent_id)
    ).scalar_one_or_none()
    assert surviving == recent_id


def test_prune_task_runs_never_deletes_running(db_sync):
    """Even a 30-day-old running row stays — recovery sweep is the
    mechanism that flips them; prune doesn't touch in-flight."""
    from sqlalchemy import select

    from backend.app.models import TaskRun
    from backend.app.tasks.maintenance import prune_task_runs

    now = datetime.now(UTC)
    ancient_id = _make_task_run(
        db_sync, status="running",
        started_at=now - timedelta(days=30),
    )
    db_sync.commit()

    prune_task_runs.apply().get()

    db_sync.expire_all()
    surviving = db_sync.execute(
        select(TaskRun.id).where(TaskRun.id == ancient_id)
    ).scalar_one_or_none()
    assert surviving == ancient_id


def test_vacuum_analyze_runs_over_high_churn_tables():
    """VACUUM (ANALYZE) runs (on its own AUTOCOMMIT connection) and reports the
    tables it touched."""
    from backend.app.tasks.maintenance import REINDEX_TABLES, VACUUM_TABLES, vacuum_analyze

    result = vacuum_analyze.apply().get()
    assert result["vacuumed"] == list(VACUUM_TABLES)
    assert result["reindexed"] == list(REINDEX_TABLES)


def test_recover_stranded_work_runs_every_sweep_even_when_one_fails(db_sync, monkeypatch):
    """One beat entry runs all the recovery sweeps; a sweep that raises must
    not stop the ones after it."""
    from backend.app.tasks import maintenance

    def boom():
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(maintenance, "recover_stalled_backup_runs", boom)
    counts = maintenance.recover_stranded_work.apply().get()
    assert counts["boom"] is None
    assert counts["recover_stalled_import_batches"] == 0
    assert counts["recover_interrupted_tasks"] == 0
    assert len(counts) == 7


def test_an_import_that_starts_clears_the_last_runs_error(db_sync, monkeypatch):
    """A row the orphan sweep failed while its job was already with a worker
    (or one retried) starts with no error and no end time, so the stale
    message does not ride through to 'complete'."""
    from backend.app.tasks import import_file

    task = ImportTask(
        batch_id=_make_batch(db_sync), source_path="/import/late.jpg", task_type="media",
        status="failed", error="orphan pending/queued swept", finished_at=datetime.now(UTC),
    )
    db_sync.add(task)
    db_sync.commit()
    task_id = task.id
    seen = {}

    def _do_import(session, row, _id):
        seen["state"] = (row.status, row.error, row.finished_at)
        return {"status": "complete"}

    monkeypatch.setattr(import_file, "_do_import", _do_import)
    import_file._run_import_task(task_id)

    assert seen["state"] == ("processing", None, None)
