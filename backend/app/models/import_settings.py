"""ImportSettings — single-row table holding the importer's tunable knobs.

Enforced as a single row via a CHECK (id = 1) constraint. The application
always SELECTs id=1 and never inserts/deletes after the initial migration.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ImportSettings(Base):
    __tablename__ = "import_settings"
    # Bare constraint name — Base.metadata's naming convention applies the
    # ck_<table>_<name> prefix, producing the final ck_import_settings_singleton.
    # Bare name — Base.metadata's naming convention prepends ck_<table>_,
    # producing ck_import_settings_singleton. The chain shipped the DOUBLED
    # ck_import_settings_ck_import_settings_singleton, because the migration
    # pre-prefixed the name and the convention prefixed it again; alembic
    # 0088 renames it to what this line has always produced.
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    import_scan_path: Mapped[str] = mapped_column(Text, nullable=False, default="/media/import", server_default="/media/import")

    min_width: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    min_height: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    skip_transparent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    transparency_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.9, server_default="0.9")

    skip_single_color: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    single_color_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.995, server_default="0.995")
    single_color_tolerance: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default="30")

    # Hamming distance over a 256-bit pHash (utils.phash, hash_size=16). The
    # unit CHANGED in migration 0098 — it used to be bits out of 64 — so the
    # old default of 10 is not this scale's 10, and 0098 resets every row.
    # This is now the cheap PRE-FILTER: the aspect + pixel gates decide, which
    # is what lets it be generous enough to catch a re-encoded rescale.
    phash_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=24, server_default="24")

    # Backup knobs.
    backup_db_nightly_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
        server_default="false",
    )
    backup_db_nightly_hour_utc: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3,
        server_default="3",
    )
    backup_db_keep_last_n: Mapped[int] = mapped_column(
        Integer, nullable=False, default=14,
        server_default="14",
    )
    # Off-site backup destination: an S3 bucket (services/backup_destination).
    # The secret key is stored sealed with the credential key, never in clear.
    backup_s3_endpoint: Mapped[str | None] = mapped_column(Text, nullable=True)
    backup_s3_bucket: Mapped[str | None] = mapped_column(String(255), nullable=True)
    backup_s3_access_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    backup_s3_secret_sealed: Mapped[str | None] = mapped_column(Text, nullable=True)
    backup_s3_region: Mapped[str] = mapped_column(
        String(64), nullable=False, default="us-east-1",
        server_default="us-east-1",
    )
    # Upload bandwidth to that bucket, in megabits per second; 0 = no limit.
    backup_upload_limit_mbps: Mapped[int] = mapped_column(
        Integer, nullable=False, default=200, server_default="200",
    )

    # Series continuation matcher. enabled gates the rescan; threshold is
    # the weighted-score cut-off (0..1) above which a pending suggestion is made.
    series_suggest_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True,
        server_default="true",
    )
    series_suggest_threshold: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.5,
        server_default="0.5",
    )
    # A new post named like an accepted series joins it without asking. Off,
    # it waits in the suggestion queue instead.
    series_autojoin_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True,
        server_default="true",
    )
    # A reader who can't open some of a series' pages yet sees them blurred
    # and locked, so they know there is more; off, the series skips them.
    # Each series can override it (tag.locked_pages).
    series_show_locked_pages: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True,
        server_default="true",
    )

    # -- Post-text translation via the Interpreter LAN service.
    # Off by default with NO default host — it needs a reachable Interpreter
    # service (the operator's, behind a reverse proxy), which not every install
    # has; the operator sets the URL and flips it on. Empty base_url OR disabled
    # → the translate sweep no-ops.
    translation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    interpreter_base_url: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default="",
    )
    translation_target_lang: Mapped[str] = mapped_column(
        Text, nullable=False, default="en", server_default="en",
    )
    # The latin-script acceptance floor for the translation gate: a translation
    # whose Interpreter-reported confidence is below this is kept as the original
    # (operator-tunable). Default 0.9 — stricter than the old
    # hardcoded 0.8, because Interpreter confidently mis-detects short ASCII
    # English (e.g. "… WIP Part 1") as a European language at ~0.86. CJK stays
    # trusted regardless (script-detected). Per-post overrides handle the misses.
    translation_min_confidence: Mapped[float] = mapped_column(
        # text() because alembic 0084 used sa.text(); see ml_settings for why
        # the form matters and why it is per-column.
        Float, nullable=False, default=0.9, server_default=text("0.9"),
    )
    # The languages the operator reads, most preferred first, as primary
    # language codes ('en', 'ja'). When the same picture was posted in several
    # languages (a comic page and its translation), the stacked gallery shows
    # the copy in the first of these on top. Empty: the earliest copy leads.
    preferred_languages: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )

    # Title-based WIP auto-tagging. When a freshly-imported post's
    # TITLE explicitly declares work-in-progress ("WIP" / "work in progress"),
    # the importer applies the `wip` system tag to its images — the artist's own
    # label, used to keep unfinished pieces out of the Explore/gallery browse. ON
    # by default (the feature works out of the box). Gates only the
    # LIVE import hook; the existing catalogue is caught by the operator-triggered
    # "Scan existing posts" backfill (which runs regardless of this flag).
    wip_title_tagging_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )

    # Check the import folder every few minutes and import what is new, so a
    # tool writing into it (a downloader's hand-off folder) needs no trigger.
    import_watch_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )

    # Remove a file from the import folder this many days after it was
    # imported (services/import_cleanup.py). Files still waiting or failed
    # stay. On by default; the Import folder card turns it off.
    import_cleanup_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )
    import_cleanup_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7",
    )
    # The last clean-up that removed files, for the Import folder card.
    import_cleanup_last_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    import_cleanup_last_removed: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
    )

    # Largest file "Save for sharing" makes, in megabytes (services/share_copy.py).
    # 10 is Discord's upload limit without Nitro.
    share_max_mb: Mapped[int] = mapped_column(
        Integer, nullable=False, default=10, server_default="10",
    )

    @classmethod
    async def load(cls, session) -> ImportSettings:
        """The singleton settings row (id=1), via an async session."""
        return (await session.execute(select(cls).where(cls.id == 1))).scalar_one()

    @classmethod
    def load_sync(cls, session) -> ImportSettings:
        """The singleton settings row (id=1), via a sync session."""
        return session.execute(select(cls).where(cls.id == 1)).scalar_one()
