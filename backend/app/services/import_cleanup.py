"""Taking imported files out of the import folder.

Curator imports a file from the import folder by hard-linking (or copying) it
into the library, so the import folder's entry is spare once the import is
done. With "Remove imported files" on, a daily pass removes each one a set
number of days after it was imported:

- only a file whose newest import finished as complete or skipped: imported,
  already in the library, or turned away by the import filters. A file still
  waiting, importing or failed stays, so it can be retried;
- only when the file and its sidecar are unchanged since that import. A tool
  that rewrote either since then is waiting for the next scan to read it;
- never a file an image or an attachment lives at;
- a file goes with the sidecars that describe it alone (`x.jpg.json`,
  `x.json`), and a post's record (`_post.json`) goes by the same rule;
- folders left empty, and untouched for a day, go too.

The waiting period lets late changes to a post (a corrected title, an added
password) still reach Curator through the file's own sidecar. After it, they
arrive through the post's record, which a downloader writes again whenever
the post changes.

`clean_import_folder(dry_run=True)` is the preview and changes nothing; the
same function with dry_run=False removes what the preview counted.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ImageRecord, ImportTask, PostAttachment
from ..utils.sidecar import import_fingerprint, is_post_record, own_sidecars

# An import that finished like this has done its work with the file.
DONE = ("complete", "skipped")
# An empty folder this recently changed may be about to receive a file.
EMPTY_FOLDER_SETTLE_SECONDS = 86400
# Folders named in the preview, most files first.
TOP_FOLDERS = 10


def _newest_tasks(session: Session, root: str) -> list[tuple[str, str, str | None, datetime | None]]:
    """Each import-folder path's newest task: (path, status, fingerprint,
    finished_at)."""
    return session.execute(
        select(ImportTask.source_path, ImportTask.status,
               ImportTask.fingerprint, ImportTask.finished_at)
        .where(ImportTask.source_path.startswith(f"{root}/", autoescape=True))
        .distinct(ImportTask.source_path)
        .order_by(ImportTask.source_path, ImportTask.id.desc())
    ).all()


def _in_use(session: Session, root: str) -> set[str]:
    """Import-folder paths an image or attachment lives at."""
    under = f"{root}/"
    used = set(session.execute(
        select(ImageRecord.path).where(ImageRecord.path.startswith(under, autoescape=True))
    ).scalars())
    used.update(session.execute(
        select(PostAttachment.path).where(PostAttachment.path.startswith(under, autoescape=True))
    ).scalars())
    return used


def _prune_empty_folders(root: Path, now: float) -> int:
    """Remove folders under `root` (not `root` itself) that are empty and
    were unchanged for a day before this pass, deepest first, so a chain of
    folders emptied together goes in one pass. Returns how many went."""
    settled = {}
    for dirpath, _dirnames, _filenames in os.walk(root):
        folder = Path(dirpath)
        if folder == root:
            continue
        try:
            settled[folder] = now - folder.stat().st_mtime >= EMPTY_FOLDER_SETTLE_SECONDS
        except OSError:
            continue
    removed = 0
    for folder in sorted(settled, key=lambda f: len(f.parts), reverse=True):
        if not settled[folder]:
            continue
        try:
            if any(folder.iterdir()):
                continue
            folder.rmdir()
            removed += 1
        except OSError:
            continue
    return removed


def clean_import_folder(
    session: Session, import_root: Path, *, days: int, dry_run: bool = True,
    now: datetime | None = None,
) -> dict:
    """Preview (dry_run) or remove the import folder's files imported at least
    `days` ago. Returns counts:
        {"files", "records", "sidecars", "folders", "days",
         "recent", "waiting", "changed", "in_use",
         "top": [{"folder", "files"}], "dry_run"}
    `recent` were imported inside the waiting period, `waiting` haven't
    finished importing (or failed), `changed` were rewritten since their
    import, and `in_use` hold a library image or attachment."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    root = Path(import_root)
    root_s = str(root).rstrip("/")
    used = _in_use(session, root_s)

    out = {"files": 0, "records": 0, "sidecars": 0, "folders": 0, "days": days,
           "recent": 0, "waiting": 0, "changed": 0, "in_use": 0, "dry_run": dry_run}
    by_folder: Counter[str] = Counter()

    for path_s, status, fingerprint, finished_at in _newest_tasks(session, root_s):
        path = Path(path_s)
        if not path.is_file():
            continue
        if status not in DONE:
            out["waiting"] += 1
            continue
        if finished_at is None or finished_at > cutoff:
            out["recent"] += 1
            continue
        if path_s in used:
            out["in_use"] += 1
            continue
        if fingerprint is None or import_fingerprint(path) != fingerprint:
            out["changed"] += 1
            continue

        record = is_post_record(path)
        sidecars = [] if record else own_sidecars(path)
        if not dry_run:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                out["changed"] += 1
                continue
            for s in sidecars:
                try:
                    s.unlink()
                except OSError:
                    pass
        out["records" if record else "files"] += 1
        out["sidecars"] += len(sidecars)
        rel = path.relative_to(root).parts
        by_folder[rel[0] if len(rel) > 1 else "."] += 1

    if not dry_run:
        out["folders"] = _prune_empty_folders(root, time.time())
    out["top"] = [{"folder": f, "files": n} for f, n in by_folder.most_common(TOP_FOLDERS)]
    return out
