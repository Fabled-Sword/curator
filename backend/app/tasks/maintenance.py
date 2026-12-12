"""Periodic maintenance: recover stuck import tasks, garbage-collect old finished tasks."""

import logging
import math
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image
from sqlalchemy import Integer, and_, cast, delete, exists, func, or_, select, tuple_, update

from ..celery_app import celery
from ..locations import CONTENT_ROOT
from ..models import (
    BackupRun,
    HeadAutoApplyRun,
    HeadTrainingRun,
    ImageRecord,
    ImportBatch,
    ImportTask,
    LibraryAuditRun,
    PostAttachment,
    TaskRun,
)
from ..utils.phash import compute_phash
from ..utils.staging import is_temp_staging_file
from ._chain import chain_holds, set_cursor
from ._sync_engine import get_sync_engine
from ._sync_engine import sync_session_factory as _sync_session_factory

log = logging.getLogger(__name__)

# High-churn tables whose dead-tuple bloat matters: the TABLESAMPLE showcase
# reads physical blocks (bloat slows it directly), and the periodic
# prune/backfill/recovery tasks generate dead tuples faster than autovacuum
# always keeps up with. VACUUM reclaims them; ANALYZE refreshes planner stats.
# Allowlist ONLY — names are interpolated into VACUUM, so they must never come
# from request input.
VACUUM_TABLES = (
    "image_record",
    "image_provenance",
    "post_attachment",
    "task_run",
    "import_task",
    "import_batch",
)
# Tables whose rows nearly all arrive and leave within days. VACUUM frees their
# dead rows but never shrinks a btree, so their indexes grow without bound:
# task_run's reached 909 MB over 13 MB of rows. Rebuilt weekly, CONCURRENTLY so
# writers carry on.
REINDEX_TABLES = ("task_run",)

# A run is stranded once it has been 'running' longer than its task's hard time
# limit (the worker has killed it by then) plus this buffer.
STALL_BUFFER_MINUTES = 5


def stall_minutes(task_name: str) -> int:
    """How long a run of `task_name` may stay in flight before a recovery sweep
    calls it stranded: the task's own hard time limit, or the app's default
    limit, plus STALL_BUFFER_MINUTES. Read from the task registry, so raising a
    task's limit moves its sweep threshold with it."""
    celery.loader.import_default_modules()
    task = celery.tasks.get(task_name)
    limit = getattr(task, "time_limit", None) or celery.conf.task_time_limit
    return math.ceil(limit / 60) + STALL_BUFFER_MINUTES


# Poison-pill cap. After being recovered (re-queued from a stuck
# 'processing' state) MAX_RECOVERY_ATTEMPTS-1 times, the next sweep
# marks the row 'failed' instead of looping. 3 = two recoveries then
# give up. A row reaches this only if it leaves NO terminal flip each
# run — i.e. it hard-crashes the worker (OOM/segfault/SIGKILL), the
# signature of a corrupt or oversized input. Caught exceptions already
# flip to terminal 'failed' and never enter this loop.
MAX_RECOVERY_ATTEMPTS = 3
ORPHAN_PENDING_THRESHOLD_MINUTES = 30

OLD_TASK_DAYS = 7
PHASH_PAGE = 500
VERIFY_PAGE = 200
# One integrity-verify chunk stops after this long and queues the rest of the
# pass, so the pass never meets its time limit. A task killed at its hard limit
# goes back on the queue (task_reject_on_worker_lost) and restarts from its own
# first image, so a single task over the whole library would repeat its first
# hour for as long as the library outgrows the limit.
_VERIFY_CHUNK_SECONDS = 600
# The image id the verify pass's next chunk starts after (see tasks._chain).
_VERIFY_CURSOR = "fc:verify:cursor"
# Title-based WIP backfill: posts scanned per keyset page.
WIP_BACKFILL_PAGE = 500
FFPROBE_TIMEOUT_SECONDS = 10
TASK_RUN_KEEP_OK_SECONDS = 24 * 3600       # 24 h
TASK_RUN_KEEP_FAILURE_SECONDS = 7 * 24 * 3600  # 7 days
# Orphaned staging files (utils.staging): cleanup_orphaned_temp_files sweeps the
# ones a killed write left behind; the min-age guard keeps it from deleting an
# in-flight download's staging file mid-write.
ORPHAN_TEMP_MIN_AGE_HOURS = 6

# Audit 2026-06-02: per-entity recovery sweep thresholds. Each must be
# > the entity's longest legitimate runtime (its task's time_limit + a
# small buffer) so the sweep never flags in-flight work.
#
# Backups: images backup has time_limit=23400s (6.5h). 7h covers it
# with a 30-min buffer.
BACKUP_STALL_THRESHOLD_MINUTES = 7 * 60
# DB backup/restore is seconds-to-minutes (35-min hard limit). It must NOT share
# the images' 7h window — a DB backup wedged on NFS would otherwise sit "running"
# for 7 hours holding the concurrency-1 maintenance_long lane. 40 min gives a small buffer over the hard limit.
BACKUP_DB_STALL_THRESHOLD_MINUTES = 40
# Library audit: scan_library_for_rule has time_limit=7500s (2h5m).
# 2h15m gives a 10-min buffer.
LIBRARY_AUDIT_STALL_THRESHOLD_MINUTES = 135
# head training has a 60-min soft limit; flag no-progress past 75.
HEAD_TRAINING_STALL_THRESHOLD_MINUTES = 75
HEAD_TRAINING_KEEP_RUNS = 20
# head auto-apply shares the 60-min soft limit; flag past 75.
HEAD_AUTO_APPLY_STALL_THRESHOLD_MINUTES = 75
HEAD_AUTO_APPLY_KEEP_RUNS = 20
# Import batches finalize only after every child ImportTask hits a
# terminal state. The recovery sweep targets the case where every
# task is done but the batch never got its closing UPDATE
# (orchestrator crashed at the wrong instant). 2h is well past any
# realistic single-batch import.
IMPORT_BATCH_STALL_THRESHOLD_MINUTES = 120

# Retention windows (terminal rows older than these get deleted by
# the daily prune sweeps). 30 days: useful for
# triage for a few weeks, then noise.
LIBRARY_AUDIT_KEEP_DAYS = 30
IMPORT_BATCH_KEEP_DAYS = 30

def _import_queue_depth() -> int | None:
    """Messages waiting in the broker's import queue, or None when the broker
    can't be read."""
    try:
        import redis

        from ..config import get_config

        client = redis.Redis.from_url(
            get_config().celery_broker_url, socket_timeout=5, socket_connect_timeout=5,
        )
        return int(client.llen("import"))
    except Exception:  # noqa: BLE001 — an unreadable broker means "don't know"
        log.warning("recover_interrupted_tasks: import queue depth unreadable", exc_info=True)
        return None


@celery.task(name="backend.app.tasks.maintenance.recover_interrupted_tasks")
def recover_interrupted_tasks() -> int:
    """Recover stuck ImportTask rows. Two distinct stuck states:

    1. 'processing' too long — worker crash mid-import. Re-queue via
       enqueue_import (routing media vs archive) and let the import
       retry. Each kind waits out its own task's hard limit plus a buffer
       (`stall_minutes`): a single media file and a whole archive run on
       very different limits, and re-queueing an import that is still
       running would process it twice.

    2. 'pending' > 30 min — enqueue-phase crash. scan_directory creates rows
       with status='pending' (commit), then in a second pass transitions to
       'queued' and calls .delay() (commit). If the scanner crashes between
       those two commits, rows are orphaned in 'pending' (never enqueued)
       with no recovery path — invisible to the 'processing' sweep above.
       Flip these to 'failed' (not re-enqueue) so the operator drains them
       via /api/import/retry-failed at their own pace; bulk-re-enqueueing
       5000+ rows would thundering-herd the import worker.

       A 'queued' row has a broker message, and in a batch larger than half
       an hour of work it is simply waiting its turn, so its age says
       nothing. It counts as orphaned only when the broker's import queue
       is empty: then its message is gone (a broker flush or restart) and
       nothing will ever run it. When the queue can't be read, queued rows
       are left alone — a queued row costs nothing to keep, and failing a
       live one loses its import.

    Returns total rows touched (recovered + marked failed).
    """
    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    media_cutoff = now - timedelta(
        minutes=stall_minutes("backend.app.tasks.import_file.import_media_file"))
    archive_cutoff = now - timedelta(
        minutes=stall_minutes("backend.app.tasks.import_file.import_archive_file"))
    orphan_cutoff = now - timedelta(minutes=ORPHAN_PENDING_THRESHOLD_MINUTES)
    with SessionLocal() as session:
        # Both sweeps used to be SELECT ids → UPDATE WHERE id IN (...) which
        # blew past psycopg's 65535-parameter ceiling once a sweep covered
        # tens of thousands of rows (operator hit it 2026-05-26 after the
        # /import deep scan piled up orphans). Folding the SELECT into the
        # UPDATE eliminates the IN-list entirely. RETURNING gives us back
        # exactly the (id, task_type) pairs that flipped so the requeue
        # can route media vs archive correctly.
        stuck_predicate = and_(
            ImportTask.status == "processing",
            or_(
                and_(ImportTask.task_type != "archive",
                     ImportTask.started_at < media_cutoff),
                and_(ImportTask.task_type == "archive",
                     ImportTask.started_at < archive_cutoff),
            ),
        )

        # POISON-PILL CIRCUIT BREAKER (Layer 1, 2026-05-28). A row that
        # leaves no terminal flip (hard worker crash: OOM/segfault/SIGKILL
        # on a corrupt or oversized input) gets re-queued by this sweep —
        # and would loop forever, re-crashing the worker each pass,
        # without a cap. Once a row has already been recovered
        # MAX_RECOVERY_ATTEMPTS-1 times, stop re-queueing it and mark it
        # 'failed' with a diagnostic so the operator can find + replace
        # the offending file. This UPDATE runs FIRST so the rows it
        # claims drop out of 'processing' before the re-queue pass.
        poison_result = session.execute(
            update(ImportTask)
            .where(stuck_predicate)
            .where(ImportTask.recovery_count >= MAX_RECOVERY_ATTEMPTS - 1)
            .values(
                status="failed",
                finished_at=now,
                error=(
                    f"crashed or stalled the worker {MAX_RECOVERY_ATTEMPTS} "
                    f"times without completing — likely a corrupt or "
                    f"oversized input. Not re-queued. Inspect/replace the "
                    f"file, then retry via /api/import/retry-failed."
                ),
            )
            .returning(ImportTask.id)
        )
        poison_ids = [r[0] for r in poison_result.all()]

        # Re-queue the remaining stuck rows (under the cap) and bump
        # their recovery_count. RETURNING (id, task_type) so the requeue
        # routes media vs archive correctly.
        stuck_result = session.execute(
            update(ImportTask)
            .where(stuck_predicate)
            .where(ImportTask.recovery_count < MAX_RECOVERY_ATTEMPTS - 1)
            .values(
                status="queued",
                started_at=None,
                recovery_count=ImportTask.recovery_count + 1,
                error="recovered from stuck state",
            )
            .returning(ImportTask.id, ImportTask.task_type)
        )
        stuck = stuck_result.all()

        orphan_statuses = ["pending"]
        if _import_queue_depth() == 0:
            orphan_statuses.append("queued")
        orphan_result = session.execute(
            update(ImportTask)
            .where(ImportTask.status.in_(orphan_statuses))
            .where(ImportTask.created_at < orphan_cutoff)
            .values(
                status="failed",
                # Without finished_at, cleanup_old_tasks (`WHERE
                # finished_at < cutoff`) never reaps these rows —
                # orphan-swept rows would become permanent table
                # tenants. Audit 2026-06-02.
                finished_at=now,
                error=(
                    "orphan pending/queued swept by recover_interrupted_tasks "
                    "(scanner likely crashed mid-enqueue); retry via "
                    "/api/import/retry-failed"
                ),
            )
        )
        orphan_count = orphan_result.rowcount or 0

        # The worker that finishes a batch's last file marks the batch
        # complete. When this sweep fails the last unfinished file instead,
        # no worker comes after it, so a batch left with nothing in flight is
        # closed here.
        in_flight = exists().where(
            ImportTask.batch_id == ImportBatch.id,
            ImportTask.status.in_(["pending", "queued", "processing"]),
        )
        session.execute(
            update(ImportBatch)
            .where(ImportBatch.status == "running")
            .where(exists().where(ImportTask.batch_id == ImportBatch.id))
            .where(~in_flight)
            .values(status="complete", finished_at=now)
        )

        session.commit()

        if stuck:
            from .import_file import enqueue_import
            for tid, task_type in stuck:
                enqueue_import(tid, task_type)

        return len(stuck) + len(poison_ids) + orphan_count


@celery.task(name="backend.app.tasks.maintenance.cleanup_old_tasks")
def cleanup_old_tasks() -> int:
    """Delete completed/skipped/failed ImportTask rows older than 7 days.

    Why 7 days: long enough to debug an issue an operator only notices days
    later; short enough that the task table stays a useful operational view
    rather than an archive.
    """
    SessionLocal = _sync_session_factory()
    cutoff = datetime.now(UTC) - timedelta(days=OLD_TASK_DAYS)
    with SessionLocal() as session:
        result = session.execute(
            delete(ImportTask)
            .where(ImportTask.status.in_(["complete", "skipped", "failed"]))
            .where(ImportTask.finished_at < cutoff)
        )
        session.commit()
        return result.rowcount or 0


def _paths_with_rows(paths: list[str]) -> set[str]:
    """The subset of `paths` that an image (its file or thumbnail) or an
    attachment row points at."""
    owned: set[str] = set()
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        for i in range(0, len(paths), 500):
            chunk = paths[i:i + 500]
            owned.update(session.execute(
                select(ImageRecord.path).where(ImageRecord.path.in_(chunk))
            ).scalars())
            owned.update(session.execute(
                select(ImageRecord.thumbnail_path).where(ImageRecord.thumbnail_path.in_(chunk))
            ).scalars())
            owned.update(session.execute(
                select(PostAttachment.path).where(PostAttachment.path.in_(chunk))
            ).scalars())
    return owned


@celery.task(name="backend.app.tasks.maintenance.cleanup_orphaned_temp_files")
def cleanup_orphaned_temp_files() -> int:
    """Delete orphaned staging files (.part, .partial, megatools' .megatmp.*)
    under the images root, left by a download/import killed mid-write. Only
    removes files older than ORPHAN_TEMP_MIN_AGE_HOURS so an in-flight
    download's staging file is never pulled out from under it, and never a
    file an image or attachment row points at, whatever its name: that file
    is library content. Returns the count removed."""
    if not CONTENT_ROOT.is_dir():
        return 0
    cutoff = datetime.now(UTC).timestamp() - ORPHAN_TEMP_MIN_AGE_HOURS * 3600
    stale: list[Path] = []
    for path in CONTENT_ROOT.rglob("*"):
        if not is_temp_staging_file(path) or not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:   # fresher may be an active download
                stale.append(path)
        except OSError as exc:
            log.warning("cleanup_orphaned_temp_files: %s: %s", path, exc)
    if not stale:
        return 0
    owned = _paths_with_rows([str(p) for p in stale])
    removed = 0
    for path in stale:
        if str(path) in owned:
            log.warning(
                "cleanup_orphaned_temp_files: keeping %s: a library row points at it",
                path,
            )
            continue
        try:
            path.unlink()
            removed += 1
        except OSError as exc:
            log.warning("cleanup_orphaned_temp_files: %s: %s", path, exc)
    if removed:
        log.info(
            "cleanup_orphaned_temp_files: removed %d orphaned staging file(s)",
            removed,
        )
    return removed


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_task_runs")
def recover_stalled_task_runs() -> int:
    """Flip task_run rows stuck in 'running' past their task's stall window to
    'error'.

    A row gets stuck when the worker dies without emitting
    task_postrun / task_failure (e.g. OOM, container restart between
    signals, signal handler raised+logged). Each row waits out its own task's
    hard time limit plus a buffer (`stall_minutes`), so the sweep never fails
    a run that is still allowed to be working.
    """
    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    total = 0

    with SessionLocal() as session:
        names = session.execute(
            select(TaskRun.task_name).where(TaskRun.status == "running").distinct()
        ).scalars().all()
        by_window: dict[int, list[str]] = {}
        for name in names:
            by_window.setdefault(stall_minutes(name), []).append(name)

        for minutes, group in by_window.items():
            cutoff = now - timedelta(minutes=minutes)
            total += session.execute(
                update(TaskRun)
                .where(TaskRun.status == "running")
                .where(TaskRun.task_name.in_(group))
                .where(TaskRun.started_at < cutoff)
                .values(
                    status="error",
                    error_type="RecoverySweep",
                    error_message=f"no completion signal received within {minutes} min",
                    finished_at=now,
                    # The same duration celery_signals.finalize records.
                    duration_ms=cast(
                        func.extract("epoch", now - TaskRun.started_at) * 1000,
                        Integer,
                    ),
                )
            ).rowcount or 0

        session.commit()
        return total


@celery.task(name="backend.app.tasks.maintenance.prune_task_runs")
def prune_task_runs() -> dict:
    """Daily retention for task_run rows.

    - 'ok' rows: deleted after TASK_RUN_KEEP_OK_SECONDS (24h default).
      Success is high-volume, not interesting after a day.
    - 'error' / 'timeout' rows: deleted after TASK_RUN_KEEP_FAILURE_SECONDS
      (7 days default). Failures are operationally interesting longer.
    - 'running' rows: NEVER deleted by this task. The recovery sweep
      (recover_stalled_task_runs) is the mechanism that flips them to
      terminal state; prune doesn't touch in-flight state.
    - 'retry' rows: treated as failures (>7d).
    - The NEWEST row of each task is never deleted, whatever its age: it is
      what the beat scheduler reads to know when a job last ran.
      Without it a weekly job's last run would be pruned after a day, and beat
      would think it had never run and fire it on every restart.
    - The newest row of each beat entry is kept too, keyed by the task AND
      the args the entry sends (`run_key`), because beat tells its entries
      apart that way: the daily siglip backfill's last run must outlive the
      hourly ccip runs of the same task. A scheduled task's rows under other
      args (the later chunks of a chained pass, which carry their cursor as
      args) age out like any other.

    Returns dict of how many rows were deleted in each bucket.
    """
    from ..beat_scheduler import run_key

    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    ok_cutoff = now - timedelta(seconds=TASK_RUN_KEEP_OK_SECONDS)
    fail_cutoff = now - timedelta(seconds=TASK_RUN_KEEP_FAILURE_SECONDS)
    newest_per_task = select(func.max(TaskRun.id)).group_by(TaskRun.task_name)
    jobs = sorted({
        run_key(e["task"], e.get("args")) for e in celery.conf.beat_schedule.values()
    })
    newest_per_job = (
        select(func.max(TaskRun.id))
        .where(tuple_(TaskRun.task_name, TaskRun.args_summary).in_(jobs))
        .group_by(TaskRun.task_name, TaskRun.args_summary)
    )
    kept = and_(TaskRun.id.not_in(newest_per_task), TaskRun.id.not_in(newest_per_job))
    with SessionLocal() as session:
        ok_deleted = session.execute(
            delete(TaskRun)
            .where(TaskRun.status == "ok")
            .where(TaskRun.finished_at < ok_cutoff)
            .where(kept)
        ).rowcount or 0
        fail_deleted = session.execute(
            delete(TaskRun)
            .where(TaskRun.status.in_(["error", "timeout", "retry"]))
            .where(TaskRun.finished_at < fail_cutoff)
            .where(kept)
        ).rowcount or 0
        session.commit()
        return {"ok_deleted": ok_deleted, "failures_deleted": fail_deleted}


@celery.task(
    name="backend.app.tasks.maintenance.fetch_search_model",
    soft_time_limit=3600, time_limit=3900,
)
def fetch_search_model() -> dict:
    """Download the files search by description needs for the embedding model
    ml_settings names: its config, tokenizer and weights. Started from the
    gallery's "Download" button, never on its own; it shows in Activity like
    any task. Fetches only what is missing, so it costs one quick check when
    everything is already there."""
    from ..models import MLSettings
    from ..scripts.download_models import ensure_cached

    with _sync_session_factory()() as session:
        model_name = MLSettings.load_sync(session).embedder_model_name
    ensure_cached(model_name)
    return {"model": model_name}


@celery.task(
    name="backend.app.tasks.maintenance.backfill_phash",
    # Audit 2026-06-02 — keyset-paginated phash recompute over the whole
    # library; legitimately runs >5 min on large libraries.
    soft_time_limit=1800, time_limit=2100,
)
def backfill_phash() -> int:
    """Recompute phash for stored images that have none. Keyset-paginated by
    id (restart-safe), NULL-only fill, idempotent. Videos legitimately keep
    phash NULL. A missing/unreadable file is logged and left NULL — never
    fails the task.

    Two sources of NULLs: images imported before import computed a phash, and migration
    0098, which cleared every phash so the library could be re-hashed at
    hash_size=16. The daily beat entry exists for the second — until
    a row is refilled it takes no part in dedup, which is why this runs on a
    schedule rather than waiting for a deep scan."""
    SessionLocal = _sync_session_factory()
    updated = 0
    last_id = 0
    with SessionLocal() as session:
        while True:
            rows = session.execute(
                select(ImageRecord)
                .where(ImageRecord.id > last_id)
                .where(ImageRecord.phash.is_(None))
                .where(ImageRecord.mime.like("image/%"))
                .order_by(ImageRecord.id.asc())
                .limit(PHASH_PAGE)
            ).scalars().all()
            if not rows:
                break
            for rec in rows:
                try:
                    with Image.open(rec.path) as im:
                        ph = compute_phash(im)
                except Exception as exc:
                    log.warning(
                        "backfill_phash: unreadable %s: %s", rec.path, exc
                    )
                    ph = None
                if ph is not None and rec.phash is None:
                    rec.phash = ph
                    updated += 1
            session.commit()
            last_id = rows[-1].id
    return updated


def _verify_one(path: Path, expected_sha: str, mime: str, sha_fn) -> str:
    """Compute the integrity verdict for one file. Status precedence:
    failed_verification (can't run) > corrupt (sha mismatch / decode
    fails) > ok (passes both). Never raises."""
    try:
        if not path.is_file():
            return "failed_verification"
        try:
            actual_sha = sha_fn(path)
        except (OSError, PermissionError):
            return "failed_verification"
        if actual_sha != expected_sha:
            return "corrupt"
        if mime and mime.startswith("image/"):
            try:
                with Image.open(path) as im:
                    im.verify()
            except Exception:
                return "corrupt"
            return "ok"
        if mime and mime.startswith("video/"):
            try:
                proc = subprocess.run(
                    ["ffprobe", "-v", "error", "-i", str(path)],
                    capture_output=True,
                    timeout=FFPROBE_TIMEOUT_SECONDS,
                )
            except FileNotFoundError:
                # ffprobe binary missing — environment problem, not file.
                return "failed_verification"
            except subprocess.TimeoutExpired:
                return "corrupt"
            return "ok" if proc.returncode == 0 else "corrupt"
        # Unknown mime — sha matched already; trust that.
        return "ok"
    except Exception as exc:
        log.warning("verify_integrity unexpected error for %s: %s", path, exc)
        return "failed_verification"


@celery.task(
    name="backend.app.tasks.maintenance.verify_integrity",
    # The default limits. A chunk stops at _VERIFY_CHUNK_SECONDS, so it meets
    # them only when one file's probe hangs.
    soft_time_limit=1500, time_limit=1800,
)
def verify_integrity(after_id: int = 0) -> dict:
    """Verify ImageRecord files: sha256 recompute + decode/probe (PIL for
    images; ffprobe for videos). Writes integrity_status (always — the column
    reflects the most recent verdict). Fail-soft per row, idempotent.

    A pass over the library runs as a chain of chunks in image-id order: each
    verifies the images after `after_id` for up to _VERIFY_CHUNK_SECONDS,
    committing per page, then queues the next from the last image it checked.
    A run with after_id 0 (the weekly schedule, or Verify on the Import page)
    starts a pass and takes over from any pass still going, whose next chunk
    then stops. Returns the chunk's verdict counts."""
    from ..services.importer import _sha256_of  # reuse the importer's helper

    if after_id == 0:
        set_cursor(_VERIFY_CURSOR, 0)
    elif not chain_holds(_VERIFY_CURSOR, after_id):
        log.info("verify chunk after id %s is stale — another pass carries on", after_id)
        return {"skipped": "another verify pass carries on", "after_id": after_id}

    SessionLocal = _sync_session_factory()
    deadline = time.monotonic() + _VERIFY_CHUNK_SECONDS
    total = 0
    counts = {"ok": 0, "corrupt": 0, "failed_verification": 0}
    last_id = after_id
    partial = False
    with SessionLocal() as session:
        while True:
            rows = session.execute(
                select(ImageRecord)
                .where(ImageRecord.id > last_id)
                .order_by(ImageRecord.id.asc())
                .limit(VERIFY_PAGE)
            ).scalars().all()
            if not rows:
                break
            for rec in rows:
                rec.integrity_status = _verify_one(
                    Path(rec.path), rec.sha256, rec.mime, _sha256_of
                )
                counts[rec.integrity_status] = (
                    counts.get(rec.integrity_status, 0) + 1
                )
                total += 1
            session.commit()
            last_id = rows[-1].id
            if time.monotonic() >= deadline:
                partial = True
                break
    if partial:
        set_cursor(_VERIFY_CURSOR, last_id)
        verify_integrity.delay(last_id)
    else:
        set_cursor(_VERIFY_CURSOR, None)
    log.info(
        "verify_integrity chunk after id %s: %s (total %d)%s",
        after_id, counts, total, f", next after id {last_id}" if partial else ", pass done",
    )
    return {"verified": total, **counts, "partial": partial, "resume_after_id": last_id}


@celery.task(
    name="backend.app.tasks.maintenance.triage_gpu_errors",
    # Bounded small-set probe (only errored images, once each), but a single
    # large original's sha256 over NFS can run tens of seconds — same quick-lane
    # tolerance rationale as verify_integrity above.
    soft_time_limit=600, time_limit=900,
)
def triage_gpu_errors() -> dict:
    """Failure triage: probe each errored GPU job's file once and write
    the verdicts (ImageRecord.integrity_status + GpuJob.triage_status) — see
    services/ml/gpu_triage.py. Time-boxed + resumable; no-op when every errored
    job is already triaged."""
    from ..services.ml.gpu_triage import triage_errored_jobs

    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        summary = triage_errored_jobs(session, time_budget_seconds=300.0)
    if summary["probed"]:
        log.info("triage_gpu_errors: %s", summary)
    return summary


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_backup_runs")
def recover_stalled_backup_runs() -> int:
    """Flip BackupRun rows stuck in running/restoring past the hard limit
    to error. Audit 2026-06-02.

    prune_backups used to claim the task_run sweep handled
    these — but that sweep only flips TaskRun rows, not the BackupRun
    artifact rows. A SIGKILL'd backup left BackupRun stuck forever
    (dashboard showed phantom in-flight backups, keep_last_n offset
    arithmetic skewed because zombies sat outside the ok/error window).
    """
    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    db_cutoff = now - timedelta(minutes=BACKUP_DB_STALL_THRESHOLD_MINUTES)
    slow_cutoff = now - timedelta(minutes=BACKUP_STALL_THRESHOLD_MINUTES)
    msg = "stranded by recovery sweep (no terminal status within the stall window)"
    with SessionLocal() as session:
        result = session.execute(
            update(BackupRun)
            .where(BackupRun.status.in_(["running", "restoring"]))
            # db backups/restores are fast (40-min window); a test restore and the
            # weekly bucket check get 7 h.
            # A media run or an off-site restore spans many chunks and hours on
            # purpose, so its window runs from its last progress, not its start.
            .where(
                or_(
                    and_(BackupRun.kind == "db", BackupRun.started_at < db_cutoff),
                    and_(
                        BackupRun.kind.in_(["media", "restore"]),
                        func.coalesce(BackupRun.last_progress_at, BackupRun.started_at)
                        < slow_cutoff,
                    ),
                    and_(BackupRun.kind.not_in(["db", "media", "restore"]),
                         BackupRun.started_at < slow_cutoff),
                )
            )
            .values(status="error", finished_at=now, error=msg)
        )
        session.commit()
        recovered = result.rowcount or 0
        if recovered:
            log.info("recover_stalled_backup_runs: recovered %d rows", recovered)
        return recovered


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_library_audit_runs")
def recover_stalled_library_audit_runs() -> int:
    """Flip LibraryAuditRun rows with no progress in the stall window to error,
    whether scanning ('running') or being applied ('applying').

    A SIGKILL'd run would otherwise hold start_audit_run's exclusive guard. The
    window runs from last_progress_at: a chunked scan stays 'running' across many
    re-enqueued chunks and can legitimately take hours, so only one that has
    stopped progressing (a dead chunk that never re-enqueued) is flagged.
    Retention is prune_library_audit_runs' job (by age), so nothing is pruned here.
    """
    return _recover_stalled_runs(
        LibraryAuditRun,
        stall_minutes=LIBRARY_AUDIT_STALL_THRESHOLD_MINUTES,
        keep_runs=None,
        label="recover_stalled_library_audit_runs",
        # A smaller-copies run being applied works in chunks the same way.
        statuses=("running", "applying"),
    )


def _recover_stalled_runs(
    model, *, stall_minutes: int, keep_runs: int | None, label: str,
    statuses: tuple[str, ...] = ("running",),
) -> int:
    """Shared recovery sweep for run-tracking tables that share the
    status/last_progress_at/started_at/finished_at/error/id columns (library
    audits, head training, head auto-apply): flip 'running' rows with no
    progress past `stall_minutes` to 'error', then prune to the last `keep_runs`
    when given. Returns the number recovered. Backups keep their own sweep:
    their window depends on the run's kind."""
    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    cutoff = now - timedelta(minutes=stall_minutes)
    with SessionLocal() as session:
        result = session.execute(
            update(model)
            .where(model.status.in_(statuses))
            .where(func.coalesce(model.last_progress_at, model.started_at) < cutoff)
            .values(
                status="error", finished_at=now,
                error=f"stranded by recovery sweep (no progress for {stall_minutes} min)",
            )
        )
        if keep_runs is not None:
            keep = session.execute(
                select(model.id).order_by(model.id.desc()).limit(keep_runs)
            ).scalars().all()
            if keep:
                session.execute(delete(model).where(model.id.not_in(keep)))
        session.commit()
        recovered = result.rowcount or 0
        if recovered:
            log.info("%s: recovered %d rows", label, recovered)
        return recovered


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_head_training_runs")
def recover_stalled_head_training_runs() -> int:
    """Flip HeadTrainingRun rows stuck in 'running' past the stall threshold to
    'error', and prune old runs to the last HEAD_TRAINING_KEEP_RUNS (retention). Runs every 5 min on the maintenance lane; no-op when idle."""
    return _recover_stalled_runs(
        HeadTrainingRun,
        stall_minutes=HEAD_TRAINING_STALL_THRESHOLD_MINUTES,
        keep_runs=HEAD_TRAINING_KEEP_RUNS,
        label="recover_stalled_head_training_runs",
    )


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_head_auto_apply_runs")
def recover_stalled_head_auto_apply_runs() -> int:
    """Flip stalled HeadAutoApplyRun 'running' rows to 'error' + prune to the
    last HEAD_AUTO_APPLY_KEEP_RUNS (retention). 5-min maintenance lane."""
    return _recover_stalled_runs(
        HeadAutoApplyRun,
        stall_minutes=HEAD_AUTO_APPLY_STALL_THRESHOLD_MINUTES,
        keep_runs=HEAD_AUTO_APPLY_KEEP_RUNS,
        label="recover_stalled_head_auto_apply_runs",
    )


# Keep ~6 months of daily head-metric snapshots (enough to see tuning trends).
HEAD_METRICS_SNAPSHOT_RETENTION_DAYS = 180


@celery.task(name="backend.app.tasks.maintenance.snapshot_head_metrics")
def snapshot_head_metrics() -> int:
    """Daily per-concept observability point: record each head-bearing
    concept's auto-applied volume, cumulative misfires/under-fires, and the
    head's measured quality — the time-series the operator tunes from. Prunes
    points older than the retention window."""
    from ..models import (
        HeadMetric,
        HeadMetricsSnapshot,
        Tag,
        TagHead,
    )
    from ..models.tag import image_tag

    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    with SessionLocal() as session:
        heads = {
            r.tag_id: r for r in session.execute(
                select(
                    TagHead.tag_id, TagHead.ap, TagHead.precision_cv,
                    TagHead.recall, TagHead.n_pos,
                )
            )
        }
        metrics = {
            r.tag_id: r for r in session.execute(
                select(
                    HeadMetric.tag_id, HeadMetric.n_misfires, HeadMetric.n_underfires
                )
            )
        }
        # .all() first: dict() of a bare Result tries the mapping protocol (a
        # Result exposes .keys()) and subscripts it, which fails.
        applied = dict(
            session.execute(
                select(image_tag.c.tag_id, func.count())
                .where(image_tag.c.source == "head_auto")
                .group_by(image_tag.c.tag_id)
            ).all()
        )
        tag_ids = set(heads) | set(metrics)
        if not tag_ids:
            return 0
        names = dict(
            session.execute(
                select(Tag.id, Tag.name).where(Tag.id.in_(tag_ids))
            ).all()
        )
        for tid in tag_ids:
            h = heads.get(tid)
            m = metrics.get(tid)
            session.add(HeadMetricsSnapshot(
                tag_id=tid, name=names.get(tid, str(tid)),
                snapshot_at=now,
                n_auto_applied=applied.get(tid, 0),
                n_misfires=m.n_misfires if m else 0,
                n_underfires=m.n_underfires if m else 0,
                ap=h.ap if h else None,
                precision_cv=h.precision_cv if h else None,
                recall=h.recall if h else None,
                n_pos=h.n_pos if h else None,
            ))
        session.execute(
            delete(HeadMetricsSnapshot).where(
                HeadMetricsSnapshot.snapshot_at
                < now - timedelta(days=HEAD_METRICS_SNAPSHOT_RETENTION_DAYS)
            )
        )
        session.commit()
        return len(tag_ids)


@celery.task(name="backend.app.tasks.maintenance.recover_stalled_import_batches")
def recover_stalled_import_batches() -> int:
    """Finalize ImportBatch rows stuck in running past the hard limit
    when NO outstanding ImportTask remains. Audit 2026-06-02.

    A batch row finalizes only after every child task hits a terminal
    state. The orphan case: scanner crashed between the last task's
    completion and the batch's closing UPDATE. The
    `/api/import/status` route then surfaces the batch as 'active'
    indefinitely while `/api/system/stats` (which uses the same
    EXISTS predicate we apply below) correctly returns null.
    """
    SessionLocal = _sync_session_factory()
    now = datetime.now(UTC)
    cutoff = now - timedelta(minutes=IMPORT_BATCH_STALL_THRESHOLD_MINUTES)
    with SessionLocal() as session:
        # Batches still 'running' past the cutoff whose tasks are all
        # terminal — there's no outstanding work, so flip the batch
        # too. Mirrors the EXISTS predicate the active-batch surfaces use.
        result = session.execute(
            update(ImportBatch)
            .where(ImportBatch.status == "running")
            .where(ImportBatch.started_at < cutoff)
            .where(
                ~select(ImportTask.id)
                .where(
                    ImportTask.batch_id == ImportBatch.id,
                    ImportTask.status.in_(["pending", "queued", "processing"]),
                )
                .exists()
            )
            .values(status="complete", finished_at=now)
        )
        session.commit()
        recovered = result.rowcount or 0
        if recovered:
            log.info(
                "recover_stalled_import_batches: finalized %d zombie batches",
                recovered,
            )
        return recovered


@celery.task(name="backend.app.tasks.maintenance.recover_stranded_work")
def recover_stranded_work() -> dict:
    """Run every recovery sweep, one after another, every 5 minutes. One that
    raises is logged and the rest still run. Returns each sweep's count."""
    sweeps = (
        recover_interrupted_tasks,
        recover_stalled_task_runs,
        recover_stalled_backup_runs,
        recover_stalled_library_audit_runs,
        recover_stalled_head_training_runs,
        recover_stalled_head_auto_apply_runs,
        recover_stalled_import_batches,
    )
    counts: dict[str, int | None] = {}
    for sweep in sweeps:
        name = getattr(sweep, "name", sweep.__name__).rsplit(".", 1)[-1]
        try:
            counts[name] = sweep()
        except Exception:
            log.exception("recovery sweep %s failed", name)
            counts[name] = None
    return counts


@celery.task(name="backend.app.tasks.maintenance.prune_library_audit_runs")
def prune_library_audit_runs() -> int:
    """Daily retention: delete terminal LibraryAuditRun rows older than
    LIBRARY_AUDIT_KEEP_DAYS. Never touches 'running'. Audit 2026-06-02.

    Audit rows carry matched_ids JSONB blobs that can hold tens of
    thousands of ids; without retention these accumulate.
    """
    SessionLocal = _sync_session_factory()
    cutoff = datetime.now(UTC) - timedelta(days=LIBRARY_AUDIT_KEEP_DAYS)
    with SessionLocal() as session:
        result = session.execute(
            delete(LibraryAuditRun)
            .where(LibraryAuditRun.status.in_(["ready", "applied", "cancelled", "error"]))
            .where(LibraryAuditRun.finished_at < cutoff)
        )
        session.commit()
        return result.rowcount or 0


@celery.task(name="backend.app.tasks.maintenance.prune_import_batches")
def prune_import_batches() -> int:
    """Daily retention: delete terminal ImportBatch rows older than
    IMPORT_BATCH_KEEP_DAYS. Cascade-deletes child ImportTask rows via
    the model relationship. Never touches 'running'. Audit 2026-06-02.
    """
    SessionLocal = _sync_session_factory()
    cutoff = datetime.now(UTC) - timedelta(days=IMPORT_BATCH_KEEP_DAYS)
    with SessionLocal() as session:
        # ORM-level delete here (not Core delete) so the
        # ImportBatch->tasks cascade fires; Core delete would skip it.
        old_batches = session.execute(
            select(ImportBatch)
            .where(ImportBatch.status.in_(["complete", "cancelled"]))
            .where(ImportBatch.finished_at < cutoff)
        ).scalars().all()
        for batch in old_batches:
            session.delete(batch)
        session.commit()
        return len(old_batches)


def _backfill_wip_tier(session, tag_id, prefilter, matcher, source) -> int:
    """One keyset-paginated pass over posts whose title matches a WIP tier, applying
    `tag_id` (stamped `source`) to their images. Coarse `prefilter` (ILIKE superset) narrows the scan; the precise
    `matcher` confirms. Idempotent-additive (ON CONFLICT DO NOTHING). Returns the row
    count newly applied."""
    from ..models import Post
    from ..models.image_provenance import ImageProvenance
    from ..services.wip_title import apply_wip_image_tags

    applied = 0
    last_id = 0
    while True:
        rows = session.execute(
            select(Post.id, Post.post_title)
            .where(Post.id > last_id)
            .where(Post.post_title.is_not(None))
            .where(or_(*[Post.post_title.ilike(p) for p in prefilter]))
            .order_by(Post.id.asc())
            .limit(WIP_BACKFILL_PAGE)
        ).all()
        if not rows:
            break
        last_id = rows[-1][0]
        match_ids = [pid for pid, title in rows if matcher(title)]
        if match_ids:
            image_ids = session.execute(
                select(ImageProvenance.image_record_id)
                .where(ImageProvenance.post_id.in_(match_ids))
            ).scalars().all()
            applied += apply_wip_image_tags(session, image_ids, tag_id, source=source)
            session.commit()
    return applied


@celery.task(
    name="backend.app.tasks.maintenance.backfill_wip_title_tags",
    # Coarse-prefiltered scan over posts; the candidate set is small on a typical
    # library, but bound it like the other full-library sweeps.
    soft_time_limit=1800, time_limit=2100,
)
def backfill_wip_title_tags() -> int:
    """Scan EXISTING posts for WIP titles and apply the `wip` system tag to their
    images — the operator-triggered back-catalogue catch-up. New
    imports are tagged live by the importer; this covers the existing library.
    Keyset-paginated, restart-safe.

    Deliberately NOT scheduled as a beat: a periodic re-run would re-apply to matching
    posts and silently undo a manual WIP removal, so it stays an explicit operator
    action (Settings → "Scan existing posts for WIP titles"). Returns rows applied.
    """
    from ..services.wip_title import (
        WIP_TITLE_SOURCE,
        WIP_TITLE_SQL_PREFILTER,
        matches_wip_title,
        resolve_wip_tag_id,
    )

    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        tag_id = resolve_wip_tag_id(session)
        if tag_id is None:
            log.warning(
                "backfill_wip_title_tags: no `wip` system tag present; nothing to do"
            )
            return 0
        applied = _backfill_wip_tier(
            session, tag_id, WIP_TITLE_SQL_PREFILTER, matches_wip_title,
            WIP_TITLE_SOURCE,
        )
    if applied:
        log.info("backfill_wip_title_tags: applied wip to %d image(s)", applied)
    return applied


@celery.task(name="backend.app.tasks.maintenance.vacuum_analyze")
def vacuum_analyze() -> dict:
    """Periodic VACUUM (ANALYZE) over the high-churn tables (VACUUM_TABLES) to
    reclaim dead-tuple bloat and refresh planner statistics, then a rebuild of
    REINDEX_TABLES' indexes. Neither can run inside a transaction block, so both
    run on an AUTOCOMMIT connection. Scheduled weekly; also operator-triggerable
    from Settings → Library → Repair.
    """
    engine = get_sync_engine()
    done = []
    reindexed = []
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for table in VACUUM_TABLES:
            conn.exec_driver_sql(f"VACUUM (ANALYZE) {table}")
            done.append(table)
        for table in REINDEX_TABLES:
            conn.exec_driver_sql(f"REINDEX TABLE CONCURRENTLY {table}")
            reindexed.append(table)
    log.info("vacuum_analyze complete: vacuumed %s, reindexed %s", done, reindexed)
    return {"vacuumed": done, "reindexed": reindexed}


@celery.task(
    name="backend.app.tasks.maintenance.group_discord_drops",
    soft_time_limit=1800, time_limit=2100,
)
def group_discord_drops() -> str:
    """Group Discord message-posts into the drops FC authors.

    Lives on the MAINTENANCE lane, not the ml lane, even though it reads SigLIP
    vectors — it does no inference and imports no ML library, and the ml-worker
    is an OPTIONAL container (B3). Routing it to 'ml' would silently disable
    grouping on every stack that runs a GPU agent and drops that container,
    which is the same trap gpu_queue.py was moved here to avoid.

    Async body under its own loop, per the _async_session contract: the sweep
    needs pgvector column reads and the shared services are async.
    """
    import asyncio

    from ..services.discord_grouping import sweep
    from ._async_session import async_session_factory

    async def _run() -> dict:
        async_factory, engine = async_session_factory()
        try:
            async with async_factory() as session:
                result = await sweep(session)
                await session.commit()
            return result
        finally:
            await engine.dispose()

    res = asyncio.run(_run())
    if not res["enabled"]:
        return "disabled"
    return (
        f"sources={res['sources']} created={res['posts_created']} "
        f"joined={res['images_joined']} merged={res['drops_merged']}"
    )


@celery.task(name="backend.app.tasks.maintenance.size_worker_lanes", bind=True)
def size_worker_lanes(self) -> dict:
    """Size every lane to its backlog, within the cap the operator set.

    ONE sweep, replacing `reconcile_worker_lanes` and `autoscale_worker_lanes`
    (2026-09-23). They were two enforcers over one number: the reconcile drove
    the pool to a stored `slots`, the autoscaler moved it away from that same
    value, and most of the autoscaler's design existed to keep the reconcile
    from undoing its work. Deleting the stored number deletes the conflict.

    It still does what the reconcile existed for. `pool_grow` is not durable —
    a worker restarted by its supervisor comes back at its ENV concurrency,
    silently below what the lane should run — and this reads the LIVE pool
    every sweep (SWEEP_PERIOD_SECONDS), so that worker is corrected on the
    next tick.

    Returns every lane's outcome INCLUDING the ones it held, each with a
    reason. A pass that only speaks when it acts cannot be debugged on the day
    it does not.

    ## It is also the only thing that MEASURES, since 2026-09-23

    It always inspected the broker to decide pool sizes, and then threw the
    reading away — while `/api/system/workers` ran the same inspect on every
    page load and the System tab polls it four times a minute.

    So one inspect now feeds three things: the sizing decision, the stored
    sample the System tab reads, and the celery roster. No request path
    touches the broker any more.

    The roster refresh gets the same replies (`replies`), so one sweep asks
    the workers once.
    """
    from ..models import WorkerLane
    from ..services.service_roster import refresh_celery_roster_sync
    from ..services.worker_control import (
        _queue_depths_sync,
        inspect_lanes_sync,
        size_lanes_sync,
        store_lane_samples_sync,
    )
    from ..services.worker_lanes import lane_for_node

    # Read INSIDE the session. Reading a column off a detached instance
    # happens to work while the attribute is still loaded and stops working
    # the moment anything expires it — a failure that would appear long after
    # this line, in a sweep nobody is watching.
    with _sync_session_factory()() as session:
        caps = {
            row.name: row.slots_cap
            for row in session.execute(select(WorkerLane)).scalars()
        }
    if not caps:
        # Migration 0103/0105 seed these, so an empty table means they have
        # not run yet. Nothing to assert — and inventing defaults here would
        # let this task disagree with the seed it is meant to be enforcing.
        return {"sized": []}

    # Measured ONCE, here, and then used three times. Passing them down is
    # what makes the reading keepable rather than an implementation detail of
    # a function that returns decisions.
    replies: dict = {}
    live = inspect_lanes_sync(replies)
    depths = _queue_depths_sync()

    # The lane this worker belongs to, from its node name (`scheduler@host`).
    # None when the task runs outside a named lane, and then every lane is
    # sized alike.
    own = lane_for_node(self.request.hostname or "")
    sized = size_lanes_sync(
        caps, live=live, depths=depths, own_lane=own.name if own else None,
    )

    with _sync_session_factory()() as session:
        store_lane_samples_sync(session, live, depths)
        refresh_celery_roster_sync(session, replies)

    for d in sized:
        if d.action not in ("held", "skipped"):
            log.info(
                "worker lanes: %s %s to %s slots — %s",
                d.lane, d.action, d.slots, d.reason,
            )
    return {
        "sized": [
            {"lane": d.lane, "action": d.action, "slots": d.slots,
             "reason": d.reason}
            for d in sized
        ],
    }
