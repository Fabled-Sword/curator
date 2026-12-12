"""scan tasks:

* ``scan_directory`` — walks the configured import path, creates an
  ImportBatch, enumerates files into ImportTasks, and enqueues
  import_media_file for each.
* ``watch_import_folder`` — the same scan on a timer, when the import
  folder is watched, so files another tool writes there need no trigger.
"""

import contextlib
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update

from ..celery_app import celery
from ..models import ImportBatch, ImportSettings, ImportTask
from ..services.archive_extractor import is_archive
from ..services.redis_client import single_flight
from ..utils.sidecar import find_sidecar, import_fingerprint, is_post_record
from ..utils.sidecar_tags import is_hydrus_txt
from ._sync_engine import sync_session_factory as _sync_session_factory

log = logging.getLogger(__name__)

# One scan of the import folder at a time, whoever asked for it: two walks
# racing would both queue the same new file. The TTL is the scan's hard time
# limit, so a killed worker frees the folder.
_SCAN_LOCK = "fc:import-scan"
_SCAN_TIME_LIMIT = 4200

# A tool writing into the import folder may put a file in place a moment
# before its sidecar. The automatic scan leaves a file with no sidecar for a
# later pass until it has been in place this long, so its post and artist
# arrive with it. A file that never gets a sidecar imports once this passes.
SIDECAR_SETTLE_SECONDS = 120


def _waiting_for_sidecar(entry: Path, now: float) -> bool:
    """True for a file placed under SIDECAR_SETTLE_SECONDS ago with no sidecar
    yet. Placement time is the inode's change time: a hard link or rename
    sets it, while the modification time can be years old."""
    if find_sidecar(entry) is not None:
        return False
    try:
        placed_at = entry.stat().st_ctime
    except OSError:
        return False
    return now - placed_at < SIDECAR_SETTLE_SECONDS


def _iter_import_files(import_root: Path):
    """Every regular file except a file's sidecar .json or Hydrus tag .txt,
    dotfiles, and .partial temp files. A post's own record (`_post.json`) is included:
    it creates the post even when the post has no files. The Importer
    dispatches by kind (post record / media / archive / other)."""
    for entry in import_root.rglob("*"):
        if not entry.is_file():
            continue
        if entry.name.startswith("."):
            continue
        if is_post_record(entry):
            yield entry
            continue
        if entry.suffix.lower() in (".json", ".partial") or is_hydrus_txt(entry):
            continue
        yield entry


def _latest_outcomes(session, statuses: list[str]) -> dict[str, tuple[str | None, str]]:
    """Each path's (fingerprint, status) on its newest task in one of `statuses`."""
    return {
        path: (fingerprint, status)
        for path, fingerprint, status in session.execute(
            select(ImportTask.source_path, ImportTask.fingerprint, ImportTask.status)
            .where(ImportTask.status.in_(statuses))
            .distinct(ImportTask.source_path)
            .order_by(ImportTask.source_path, ImportTask.id.desc())
        ).all()
    }


def _file_part(fingerprint: str) -> str:
    """The file's own mtime and size from an `import_fingerprint`, without
    its sidecar's."""
    return ":".join(fingerprint.split(":", 2)[:2])


def _unchanged(before: str, now: str | None, status: str) -> bool:
    """Whether a path a quick scan has already read is left alone.

    An imported path is read again when its file, sidecar or post record
    changes, which updates the image it holds. A skipped path is read again
    only when the file itself changes: a subscription check rewrites the
    sidecar of every post it revisits, and no sidecar turns a skip (a copy of
    a picture already held, a file the import filters reject) into an import.
    The re-read scan mode reads skipped files again on request."""
    if before == now:
        return True
    return status == "skipped" and now is not None and _file_part(before) == _file_part(now)


def _task_type(entry: Path) -> str:
    # Archives route to import_archive_file (larger time budget): they run
    # the per-member pipeline inline.
    if is_post_record(entry):
        return "post"
    return "archive" if is_archive(entry) else "media"


@celery.task(
    name="backend.app.tasks.scan.scan_directory",
    bind=True,
    # Large libraries make the scan legitimately long. The soft limit gives
    # the task a clean exit window before the hard kill.
    soft_time_limit=3600, time_limit=_SCAN_TIME_LIMIT,
)
def scan_directory(self, triggered_by: str = "manual",
                   mode: str = "quick") -> int | None:
    """Walks the import root and creates ImportTasks. `mode` is 'quick',
    'deep' or 'reread'; deep also enqueues a library-wide phash backfill and
    (via Importer.deep) re-derives on already-imported files, and reread
    imports again every file whose last import was skipped. Returns the
    batch id, or None when another scan of the folder is running."""
    return scan_import_folder(triggered_by=triggered_by, mode=mode)


@celery.task(
    name="backend.app.tasks.scan.watch_import_folder",
    bind=True,
    soft_time_limit=3600, time_limit=_SCAN_TIME_LIMIT,
)
def watch_import_folder(self) -> dict:
    """Beat-fired: a quick scan of the import folder when it is watched.
    A pass that finds nothing new leaves no batch behind."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        if not ImportSettings.load_sync(session).import_watch_enabled:
            return {"skipped": "the import folder is not watched"}
    batch_id = scan_import_folder(triggered_by="watch", mode="quick")
    return {"batch_id": batch_id}


@celery.task(
    name="backend.app.tasks.scan.clean_import_folder_task",
    bind=True,
    # One stat per file the folder has ever imported: minutes on network
    # storage. The limits are the backstop for a wedged filesystem.
    soft_time_limit=1800, time_limit=2400,
)
def clean_import_folder_task(self, dry_run: bool = True) -> dict:
    """Preview (the default) or remove the import folder's files imported
    more than the set number of days ago (services/import_cleanup.py). Runs
    whether or not the daily clean-up is switched on, so the preview can be
    read before switching it on."""
    return run_import_cleanup(dry_run=dry_run)


@celery.task(
    name="backend.app.tasks.scan.scheduled_import_cleanup",
    bind=True,
    soft_time_limit=1800, time_limit=2400,
)
def scheduled_import_cleanup(self) -> dict:
    """Beat-fired daily: the import-folder clean-up, when it is switched on."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        if not ImportSettings.load_sync(session).import_cleanup_enabled:
            return {"skipped": "removing imported files is off"}
    return run_import_cleanup(dry_run=False)


def run_import_cleanup(*, dry_run: bool) -> dict:
    """The clean-up under the import folder's lock, so a scan never queues a
    file the clean-up is removing. A removal that finds the lock held returns
    {"skipped": ...} and runs again next time; a preview needs no lock."""
    from ..services.import_cleanup import clean_import_folder

    with contextlib.ExitStack() as stack:
        if not dry_run and not stack.enter_context(_import_folder_lock("clean-up")):
            return {"skipped": "a scan of the import folder is running"}
        SessionLocal = _sync_session_factory()
        with SessionLocal() as session:
            settings = ImportSettings.load_sync(session)
            result = clean_import_folder(
                session, Path(settings.import_scan_path),
                days=settings.import_cleanup_days, dry_run=dry_run,
            )
            if not dry_run:
                settings.import_cleanup_last_at = datetime.now(UTC)
                settings.import_cleanup_last_removed = result["files"] + result["records"]
                session.commit()
            return result


def _import_folder_lock(who: str):
    """Hold the import folder's lock for one scan or clean-up; yields False
    when another holds it."""
    return single_flight(_SCAN_LOCK, _SCAN_TIME_LIMIT, f"import-folder {who}")


def scan_import_folder(*, triggered_by: str, mode: str) -> int | None:
    """One scan, under the folder's lock. None when another scan holds it,
    or when an automatic pass found nothing new."""
    with _import_folder_lock(f"scan ({triggered_by})") as took:
        if not took:
            return None
        return _scan_locked(triggered_by=triggered_by, mode=mode)


def _scan_locked(*, triggered_by: str, mode: str) -> int | None:
    watch = triggered_by == "watch"
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        settings = ImportSettings.load_sync(session)
        import_root = Path(settings.import_scan_path)

        batch = ImportBatch(
            triggered_by=triggered_by,
            source_path=str(import_root),
            scan_mode=mode,
            status="running",
        )
        session.add(batch)
        session.flush()
        batch_id = batch.id

        # A path already queued or importing is always left alone.
        #
        # quick: a path already imported or skipped is left alone while its
        #   fingerprint is unchanged. When its sidecar, post record or bytes
        #   change it is queued again as a refresh, which updates the image
        #   it already holds. A watched scan treats a failed path the same
        #   way, so a file that keeps failing is not retried every few
        #   minutes; Retry and Scan now still retry it.
        #
        # deep: every path not in flight is queued again: deep scan exists
        #   to re-touch already-imported files (refresh sidecar metadata,
        #   fill NULL phash, fill NULL artist via Importer._deep_rederive).
        #
        # reread: only the paths whose last import was skipped, read as new
        #   files, so a change to the import rules reaches files they turned
        #   away before.
        in_flight = set(session.execute(
            select(ImportTask.source_path).where(
                ImportTask.status.in_(["pending", "queued", "processing"]),
            )
        ).scalars().all())
        done: dict[str, tuple[str | None, str]] = {}
        if mode != "deep":
            done_statuses = ["complete", "skipped"] + (["failed"] if watch else [])
            done = _latest_outcomes(session, done_statuses)

        # Walk and enumerate.
        files_seen = 0
        now = time.time()
        for entry in _iter_import_files(import_root):
            entry_str = str(entry)
            if entry_str in in_flight:
                continue
            before = done.get(entry_str)
            if mode == "reread":
                if before is None or before[1] != "skipped":
                    continue
                refresh = False
                fingerprint = import_fingerprint(entry)
            else:
                refresh = before is not None
                if refresh and before[0] is None:
                    continue
                fingerprint = import_fingerprint(entry)
                if refresh and _unchanged(before[0], fingerprint, before[1]):
                    continue
            # A post record is its own description; only files wait for one.
            if watch and not is_post_record(entry) and _waiting_for_sidecar(entry, now):
                continue
            try:
                size = entry.stat().st_size
            except OSError:
                size = None
            task = ImportTask(
                batch_id=batch_id,
                source_path=entry_str,
                task_type=_task_type(entry),
                status="pending",
                size_bytes=size,
                fingerprint=fingerprint,
                refresh=refresh,
            )
            session.add(task)
            files_seen += 1

        if watch and files_seen == 0:
            # The watch runs every few minutes; an empty pass is not news.
            session.rollback()
            return None

        batch.total_files = files_seen
        # If the walk enqueued nothing (every file was already on a
        # non-failed ImportTask from a prior scan), there's no
        # import_media_file message that would ever flip this batch to
        # 'complete' — finalize it now so the active-batch query in
        # /api/system/stats doesn't get stuck reporting all-zero
        # counters from an empty scan.
        if files_seen == 0:
            batch.status = "complete"
            batch.finished_at = datetime.now(UTC)
        session.commit()

        # Mark the whole batch queued and commit, then hand each file to the
        # worker (media vs archive) via the shared router. The status is
        # written before the first enqueue because a worker can finish a
        # file while later ones are still being enqueued; a write after the
        # enqueue would put that finished file back to queued.
        from .import_file import enqueue_import

        queued = session.execute(
            select(ImportTask.id, ImportTask.task_type).where(
                ImportTask.batch_id == batch_id, ImportTask.status == "pending",
            )
        ).all()
        session.execute(
            update(ImportTask)
            .where(ImportTask.batch_id == batch_id, ImportTask.status == "pending")
            .values(status="queued")
        )
        session.commit()
        for task_id, task_type in queued:
            enqueue_import(task_id, task_type)

        if mode == "deep":
            from .maintenance import backfill_phash

            backfill_phash.delay()

    return batch_id
