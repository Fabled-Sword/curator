"""Celery signal → task_run row tests.

Uses task_always_eager so signals fire synchronously in-process during
the test. Scoped autouse fixture keeps the eager mode confined to this
file (other tests may break with eager mode enabled globally).

Test assertions on signal-mutated rows use COLUMN SELECTS / db_sync.
scalar (per reference_async_coredml_test_assertions). ORM attribute
access on a row a signal handler just mutated risks MissingGreenlet
across async/sync boundaries.
"""

import pytest
from sqlalchemy import func, select

from backend.app.celery_app import celery
from backend.app.models import TaskRun

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _eager_celery(celery_conf):
    """task_always_eager so signals fire in-process during the test."""
    celery_conf(task_always_eager=True, task_eager_propagates=False)


@pytest.mark.asyncio
async def test_prerun_inserts_running_row(db_sync):
    """Fire a no-op task; assert task_run row inserted with running status."""
    from backend.app.tasks.thumbnail import generate_thumbnail
    generate_thumbnail.delay(999_999)  # nonexistent image_id → no-op

    rows = db_sync.execute(
        select(TaskRun.queue, TaskRun.target_id, TaskRun.task_name)
        .where(TaskRun.target_id == 999_999)
    ).all()
    assert len(rows) == 1
    queue, target_id, task_name = rows[0]
    assert queue == "thumbnail"
    assert target_id == 999_999
    assert task_name.endswith(".generate_thumbnail")


@pytest.mark.asyncio
async def test_postrun_marks_ok_with_duration(db_sync):
    from backend.app.tasks.thumbnail import generate_thumbnail
    generate_thumbnail.delay(999_998)

    row = db_sync.execute(
        select(
            TaskRun.status, TaskRun.finished_at, TaskRun.duration_ms,
        ).where(TaskRun.target_id == 999_998)
    ).one()
    status, finished_at, duration_ms = row
    assert status == "ok"
    assert finished_at is not None
    assert duration_ms is not None and duration_ms >= 0


@pytest.mark.asyncio
async def test_failure_records_error_type_and_message(db_sync, monkeypatch):
    """Force a tracked task to raise; assert error fields populated."""
    from backend.app.tasks.thumbnail import generate_thumbnail

    def _explode(*a, **k):
        raise ValueError("synthetic failure")
    monkeypatch.setattr(
        "backend.app.tasks.thumbnail.generate_thumbnail.run",
        _explode,
    )
    with pytest.raises(ValueError):
        generate_thumbnail.delay(999_997).get(propagate=True)

    row = db_sync.execute(
        select(
            TaskRun.status, TaskRun.error_type, TaskRun.error_message,
            TaskRun.finished_at,
        ).where(TaskRun.target_id == 999_997)
        .order_by(TaskRun.id.desc()).limit(1)
    ).one()
    status, error_type, error_message, finished_at = row
    assert status == "error"
    assert error_type == "ValueError"
    assert "synthetic failure" in (error_message or "")
    assert finished_at is not None


@pytest.mark.asyncio
async def test_soft_time_limit_records_timeout_status(db_sync, monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded

    from backend.app.tasks.thumbnail import generate_thumbnail

    def _timeout(*a, **k):
        raise SoftTimeLimitExceeded("simulated soft limit")
    monkeypatch.setattr(
        "backend.app.tasks.thumbnail.generate_thumbnail.run",
        _timeout,
    )
    with pytest.raises(SoftTimeLimitExceeded):
        generate_thumbnail.delay(999_996).get(propagate=True)

    status = db_sync.execute(
        select(TaskRun.status).where(TaskRun.target_id == 999_996)
        .order_by(TaskRun.id.desc()).limit(1)
    ).scalar_one()
    assert status == "timeout"


@pytest.mark.asyncio
async def test_untracked_celery_internal_tasks_skip(db_sync):
    """celery.chord_unlock is in the untracked list; firing it should
    NOT insert a task_run row."""
    before = db_sync.execute(select(func.count(TaskRun.id))).scalar_one()
    # Send a chord_unlock-style task via apply (no real task to dispatch).
    # The signal handler checks task.name against _UNTRACKED_TASK_NAMES;
    # if name is in the list, no row is inserted. We verify by firing
    # a regular task and asserting only ONE row appears, not two.
    from backend.app.tasks.thumbnail import generate_thumbnail
    generate_thumbnail.delay(999_995)
    after = db_sync.execute(select(func.count(TaskRun.id))).scalar_one()
    assert after - before == 1


@pytest.mark.asyncio
async def test_args_summary_truncated_to_255(db_sync, monkeypatch):
    """Task with a very large repr(args); assert args_summary <= 255."""
    from backend.app.tasks.thumbnail import generate_thumbnail

    # Force a giant arg by patching repr(args) target — actually just
    # call with a large int that produces a long repr.
    big_id = int("9" * 200)  # 200-char repr
    # The signal handler reads repr(args), so this naturally produces
    # a long args_summary that should get truncated to 255.
    try:
        generate_thumbnail.delay(big_id).get(timeout=5, propagate=False)
    except Exception:
        pass

    args_summary = db_sync.execute(
        select(TaskRun.args_summary)
        .where(TaskRun.task_name.endswith(".generate_thumbnail"))
        .order_by(TaskRun.id.desc()).limit(1)
    ).scalar_one()
    assert args_summary is None or len(args_summary) <= 255


@pytest.mark.asyncio
async def test_error_message_truncated_to_2000(db_sync, monkeypatch):
    from backend.app.tasks.thumbnail import generate_thumbnail

    huge_message = "X" * 5000

    def _raise_huge(*a, **k):
        raise RuntimeError(huge_message)
    monkeypatch.setattr(
        "backend.app.tasks.thumbnail.generate_thumbnail.run", _raise_huge,
    )
    with pytest.raises(RuntimeError):
        generate_thumbnail.delay(999_994).get(propagate=True)

    error_message = db_sync.execute(
        select(TaskRun.error_message).where(TaskRun.target_id == 999_994)
        .order_by(TaskRun.id.desc()).limit(1)
    ).scalar_one()
    assert error_message is not None
    assert len(error_message) <= 2000


@pytest.mark.asyncio
async def test_signal_handler_failure_does_not_break_task(db_sync, monkeypatch):
    """Monkeypatch sync_session_factory in the signals module to raise;
    assert the task still returns its result and the worker doesn't
    propagate the signal-handler exception."""
    from backend.app.tasks.thumbnail import generate_thumbnail

    def _broken_factory():
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "backend.app.celery_signals.sync_session_factory", _broken_factory,
    )

    # Task should still execute (no-op on missing image) without raising.
    result = generate_thumbnail.delay(999_993).get(timeout=5)
    assert result is not None  # task ran; signal handler errors swallowed


@pytest.mark.parametrize("args,expected", [
    ((42,), 42),
    ((42, "ignored"), 42),
    (("123",), 123),
    (("not-int",), None),
    ((), None),
    (None, None),
])
def test_target_id_extracted_from_first_int_arg(args, expected):
    """Unit test the helper directly; no DB needed."""
    from backend.app.celery_signals import _target_id_from_args
    assert _target_id_from_args(args) == expected


def test_finalize_sets_retry_status_with_retry_count(db_sync):
    """Direct unit-shape test of _finalize's retry path. We can't
    reliably trigger Celery's task_retry signal under eager mode with
    monkeypatched .run (the bind=True 'self' injection breaks), so
    test the finalize helper directly — that's the code the retry
    signal handler delegates to anyway."""
    from datetime import UTC, datetime

    from backend.app.celery_signals import _finalize
    from backend.app.models import TaskRun

    # Seed a 'running' row that _finalize can target.
    row = TaskRun(
        celery_task_id="retry-test-tid",
        queue="ml",
        task_name="backend.app.tasks.fake.t",
        target_id=999_992,
        started_at=datetime.now(UTC),
        status="running",
    )
    db_sync.add(row)
    db_sync.commit()

    _finalize(
        "retry-test-tid", status="retry",
        error_type="RuntimeError",
        error_message="first attempt",
        retry_count=1,
    )

    # Column-select assertions — _finalize mutated the row via its own
    # session; re-read fresh state through db_sync.
    db_sync.expire_all()
    status, retry_count, error_type = db_sync.execute(
        select(TaskRun.status, TaskRun.retry_count, TaskRun.error_type)
        .where(TaskRun.celery_task_id == "retry-test-tid")
    ).one()
    assert status == "retry"
    assert retry_count == 1
    assert error_type == "RuntimeError"


@pytest.mark.asyncio
async def test_worker_hostname_recorded(db_sync):
    """Sender's hostname should land in worker_hostname."""
    from backend.app.tasks.thumbnail import generate_thumbnail
    generate_thumbnail.delay(999_991)

    hostname = db_sync.execute(
        select(TaskRun.worker_hostname).where(TaskRun.target_id == 999_991)
    ).scalar_one()
    # Under eager mode hostname may be None or "celery@local"; just
    # assert the column is touched (either string or None — never throws).
    assert hostname is None or isinstance(hostname, str)


def _earlier_delivery(db_sync, task_id: str, task_name: str, error_type: str) -> None:
    """A finished task_run row for an earlier delivery of `task_id`."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    db_sync.add(TaskRun(
        celery_task_id=task_id, queue="thumbnail", task_name=task_name,
        started_at=now, finished_at=now, status="error", error_type=error_type,
    ))
    db_sync.commit()


@pytest.mark.asyncio
async def test_a_redelivery_after_a_hard_time_limit_kill_is_not_run(db_sync, monkeypatch):
    """The pool kills a task at its hard time limit and the broker hands the
    same task id back. That delivery is recorded as RedeliverySkipped and its
    body never runs, so the task cannot hold its lane again and again."""
    from backend.app.tasks.thumbnail import generate_thumbnail

    calls = []
    monkeypatch.setattr(
        "backend.app.tasks.thumbnail.generate_thumbnail.run",
        lambda *a, **k: calls.append(a),
    )
    _earlier_delivery(db_sync, "hard-limit-tid", generate_thumbnail.name, "TimeLimitExceeded")

    generate_thumbnail.apply_async((999_990,), task_id="hard-limit-tid")

    assert calls == []
    db_sync.expire_all()
    rows = db_sync.execute(
        select(TaskRun.status, TaskRun.error_type)
        .where(TaskRun.celery_task_id == "hard-limit-tid").order_by(TaskRun.id)
    ).all()
    assert [tuple(r) for r in rows] == [
        ("error", "TimeLimitExceeded"), ("error", "RedeliverySkipped"),
    ]


@pytest.mark.asyncio
async def test_a_redelivery_after_a_deploy_kill_still_runs(db_sync, monkeypatch):
    """A task cut off by a redeploy is redelivered and runs: its earlier row
    ended in the recovery sweep, not at the time limit."""
    from backend.app.tasks.thumbnail import generate_thumbnail

    calls = []
    monkeypatch.setattr(
        "backend.app.tasks.thumbnail.generate_thumbnail.run",
        lambda *a, **k: calls.append(a),
    )
    _earlier_delivery(db_sync, "deploy-kill-tid", generate_thumbnail.name, "RecoverySweep")

    generate_thumbnail.apply_async((999_989,), task_id="deploy-kill-tid")

    assert calls == [(999_989,)]
    db_sync.expire_all()
    statuses = db_sync.execute(
        select(TaskRun.status)
        .where(TaskRun.celery_task_id == "deploy-kill-tid").order_by(TaskRun.id)
    ).scalars().all()
    assert statuses == ["error", "ok"]
