"""Curator no longer downloads: drop what downloading kept.

A separate downloader fetches posts and files; Curator imports the folder it writes. This
drops the tables and columns that only the downloaders, the source schedule,
credentials, the membership roster and the browser extension used:

- tables: credential, download_event, external_link, the per-platform seen and
  failed media ledgers, platform_membership, artist_membership_suggestion and
  membership_sync;
- source: everything but its artist, platform, url and display name;
- artist: is_subscription, auto_check, check_interval_seconds;
- import_settings: the download and external-download settings;
- app_setting rows the removed code kept (the scheduler tick, the extension's
  key, the Discord author labels).

There is no downgrade: the data these held is gone, and the code that read it
is too. Restore the backup taken before this migration to go back.

Revision ID: 0149
Revises: 0148
Create Date: 2026-11-25

"""
from alembic import op

revision = "0149"
down_revision = "0148"
branch_labels = None
depends_on = None

# Children before the tables they point at.
_TABLES = (
    "artist_membership_suggestion",
    "platform_membership",
    "membership_sync",
    "credential",
    "download_event",
    "external_link",
    "patreon_seen_media",
    "patreon_failed_media",
    "subscribestar_seen_media",
    "subscribestar_failed_media",
    "discord_seen_media",
    "discord_failed_media",
)

_SOURCE_COLUMNS = (
    "enabled",
    "config_overrides",
    "last_checked_at",
    "last_error",
    "error_type",
    "check_interval_override",
    "consecutive_failures",
    "backfill_runs_remaining",
)

_ARTIST_COLUMNS = ("is_subscription", "auto_check", "check_interval_seconds")

_IMPORT_SETTINGS_COLUMNS = (
    "download_rate_limit_seconds",
    "download_validate_files",
    "download_schedule_default_seconds",
    "download_event_retention_days",
    "download_revisit_days",
    "download_failure_warning_threshold",
    "extdl_mega_enabled",
    "extdl_gdrive_enabled",
    "extdl_mediafire_enabled",
    "extdl_dropbox_enabled",
    "extdl_pixeldrain_enabled",
    "extdl_max_file_mb",
)

_APP_SETTING_KEYS = ("scheduler_last_tick_at", "extension_api_key", "discord_author_labels")


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
    for column in _SOURCE_COLUMNS:
        op.execute(f"ALTER TABLE source DROP COLUMN IF EXISTS {column}")
    for column in _ARTIST_COLUMNS:
        op.execute(f"ALTER TABLE artist DROP COLUMN IF EXISTS {column}")
    for column in _IMPORT_SETTINGS_COLUMNS:
        op.execute(f"ALTER TABLE import_settings DROP COLUMN IF EXISTS {column}")
    keys = ", ".join(f"'{k}'" for k in _APP_SETTING_KEYS)
    op.execute(f"DELETE FROM app_setting WHERE key IN ({keys})")


def downgrade() -> None:
    raise NotImplementedError(
        "0149 drops the download tables and their data; restore the backup "
        "taken before it to go back."
    )
