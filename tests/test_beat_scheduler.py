"""Beat takes each job's last run from task_run, not a shelve file.

The default scheduler forgot everything on each container recreate and waited
a full interval before any job, so with several redeploys a day no daily or
weekly job had run since 2026-09-21.
"""
from datetime import UTC, datetime, timedelta

import pytest
from celery.beat import ScheduleEntry
from celery.schedules import schedule

from backend.app.beat_scheduler import NEVER, last_runs, run_key, seed
from backend.app.celery_app import celery
from backend.app.celery_signals import summarize_args
from backend.app.models import TaskRun

DAY = 86400.0


def _entry(task, every=DAY, args=()):
    return ScheduleEntry(
        name=task, task=task, schedule=schedule(every, app=celery), args=args, app=celery,
    )


def test_a_job_that_ran_recently_waits_only_the_remainder():
    entry = _entry("t.daily")
    seed([entry], {run_key("t.daily", ()): datetime.now(UTC) - timedelta(hours=20)})
    due, next_in = entry.is_due()
    assert not due
    assert 3 * 3600 < next_in <= 4 * 3600 + 5


def test_an_overdue_job_is_due_at_once():
    """The live case: daily jobs last ran three days before the restart."""
    entry = _entry("t.daily")
    seed([entry], {run_key("t.daily", ()): datetime.now(UTC) - timedelta(days=3)})
    assert entry.is_due()[0]


def test_a_job_with_no_recorded_run_is_due_now():
    entry = _entry("t.never")
    seed([entry], {})
    assert entry.last_run_at == NEVER
    assert entry.is_due()[0]


def test_entries_of_one_task_with_different_args_keep_their_own_last_run():
    """The GPU backfill runs for ccip hourly and for embed daily. The hourly
    run must not count as the daily one's, or the daily entry waits a fresh
    day after every restart and never fires."""
    hourly = _entry("t.backfill", every=3600.0, args=("ccip",))
    daily = _entry("t.backfill", args=("embed",))
    now = datetime.now(UTC)
    seed([hourly, daily], {
        run_key("t.backfill", ("ccip",)): now - timedelta(minutes=10),
        run_key("t.backfill", ("embed",)): now - timedelta(days=2),
    })
    assert not hourly.is_due()[0]
    assert daily.is_due()[0]


def test_a_job_whose_args_never_ran_is_due_even_if_its_sibling_did():
    daily = _entry("t.backfill", args=("embed",))
    seed([daily], {run_key("t.backfill", ("ccip",)): datetime.now(UTC)})
    assert daily.last_run_at == NEVER


def test_args_read_the_same_whether_sent_as_a_tuple_or_a_list():
    """Beat entries hold tuples; the worker decodes a list off the broker."""
    assert summarize_args(("ccip",)) == summarize_args(["ccip"]) == "['ccip']"
    assert summarize_args(()) == summarize_args(None) == "[]"


def test_the_scheduler_is_the_one_celery_uses():
    assert celery.conf.beat_scheduler == "backend.app.beat_scheduler:TaskRunScheduler"


@pytest.mark.integration
def test_last_runs_reads_the_newest_start_per_task_and_args(db_sync):
    now = datetime.now(UTC)
    for name, args, ago in [
        ("t.a", "[]", 30), ("t.a", "[]", 2), ("t.b", "['ccip']", 1),
        ("t.b", "['embed']", 40),
    ]:
        db_sync.add(TaskRun(
            celery_task_id="x", queue="maintenance", task_name=name,
            args_summary=args, started_at=now - timedelta(hours=ago), status="ok",
        ))
    db_sync.flush()

    got = last_runs(db_sync, [
        run_key("t.a", ()), run_key("t.b", ("embed",)), run_key("t.c", ()),
    ])

    assert set(got) == {("t.a", "[]"), ("t.b", "['embed']")}
    assert abs((got[("t.a", "[]")] - (now - timedelta(hours=2))).total_seconds()) < 1
    assert abs((got[("t.b", "['embed']")] - (now - timedelta(hours=40))).total_seconds()) < 1
