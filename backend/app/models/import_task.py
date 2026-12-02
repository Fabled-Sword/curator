"""ImportTask — a single source file to import as part of a batch.

State machine: pending -> queued -> processing -> complete | skipped | failed.
Workers crashing mid-task leave rows in 'processing'; the recovery sweep
(tasks/maintenance.py::recover_interrupted_tasks) re-queues rows that have
been processing longer than the stuck-task threshold.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class ImportTask(Base):
    __tablename__ = "import_task"


    __table_args__ = (
        Index("ix_import_task_created_at_desc", text("created_at DESC")),
        # Unindexed FK.
        Index("ix_import_task_result_image_id", "result_image_id"),
        # Bare name: the metadata naming convention prepends ck_<table>_.
        CheckConstraint(
            "placement IN ('linked', 'copied')", name="placement",
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batch.id", ondelete="CASCADE"), nullable=False, index=True
    )

    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    task_type: Mapped[str] = mapped_column(String(16), nullable=False)  # media|archive|post
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True, server_default="pending")

    # Poison-pill circuit breaker (alembic 0026). recovery_count tracks
    # how many times the stuck-task sweep has re-queued this row; after
    # the cap it's failed with a diagnostic instead of looping. refetched
    # bounds the one-shot re-download remediation to a single attempt.
    recovery_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    refetched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    result_image_id: Mapped[int | None] = mapped_column(
        ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # How the file reached the library: 'linked' (a hard link, no extra
    # space) or 'copied' (the import folder is on another mount). NULL
    # when the task placed no file: a duplicate, a skip, a failure.
    placement: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # What the file and its description looked like when the scan queued it:
    # the file's mtime and size, and its sidecar's mtime (a post record's own
    # mtime and size). A quick scan re-reads an imported path whose
    # fingerprint has changed, so a rewritten sidecar or record reaches the
    # library. NULL for tasks that predate it, which are never re-read.
    fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Queued because an already-imported path changed: the import re-applies
    # the sidecar to the image it already holds, as a deep scan does.
    refresh: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    batch = relationship("ImportBatch", back_populates="tasks")
