"""backup_run — operator-facing artifact record for a backup run.

One row per run: kind 'db' (a database dump), 'media' (the off-site upload of
images and attachments, which spans many task chunks), 'restore', 'reconcile'
(the weekly bucket check) or 'test' (a test restore). Lifecycle
tracking (started_at/finished_at/duration_ms/exception text) lives
in task_run — this row records artifact metadata: file
paths, sizes, tag (retention protection), and restore lineage via
restored_from_id.

Status values (String, not Postgres ENUM — per
feedback_check_existing_enums):
  pending   — created but task hasn't started yet (rare; usually
              status starts as 'running' from the task body).
  running   — backup task is in flight.
  ok        — artifact successfully written.
  error     — task raised; error column populated.
  restoring — this row represents a restore attempt (kind = restored
              kind); linked to source via restored_from_id.
  restored  — restore completed successfully.
"""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class BackupRun(Base):
    __tablename__ = "backup_run"


    __table_args__ = (
        # alembic 0017: reporting indexes, never declared on the model.
        Index("ix_backup_run_kind_started", "kind", text("started_at DESC")),
        Index("ix_backup_run_status_finished", "status", text("finished_at DESC")),
        Index("ix_backup_run_tag_partial", "tag", postgresql_where=text("tag IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No index=True: ix_backup_run_kind_started (above) already leads with
    # `kind`, so a single-column index on it was pure write cost.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        # No index=True — ix_backup_run_status_finished leads with `status`.
        String(16), nullable=False, default="pending",
        server_default="pending",
    )
    tag: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    triggered_by: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True,
    )
    sql_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, server_default="{}",
    )
    # Self-referential FK, unindexed until 0089: SET NULL has to find
    # the rows pointing at a deleted run before it can null them.
    # Heartbeat of a run that spans hours (the media backup): set as it makes
    # progress, and what the stall sweep measures its silence from.
    last_progress_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    restored_from_id: Mapped[int | None] = mapped_column(
        ForeignKey("backup_run.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
