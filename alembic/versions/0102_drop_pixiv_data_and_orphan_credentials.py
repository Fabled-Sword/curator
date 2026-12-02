"""Drop pixiv's ledgers, and delete credentials for platforms FC no longer has.

Phase 1 unregistered pixiv
and the commit alongside this one deleted its client, downloader, ingester and
models. This removes the data those models described, and the stored secrets of
every platform that has been retired.

## The two ledger tables

`pixiv_seen_media` and `pixiv_failed_media` are the per-source seen / dead-letter
ledgers for a downloader that no longer exists. They were created in
`0089_baseline.py`, so dropping them needs a new revision rather than an edit
there.

## The credentials

Written as *delete every credential whose platform is not registered* rather
than as `platform = 'pixiv'`, on purpose. That is
what makes one migration cover two retirements:

- **pixiv** — a live OAuth refresh token for a service FC no longer talks to.
- **deviantart** — DeviantArt was retired in code on 2026-08-27
  and left its stored session behind; seven weeks later it was still there.

And it is the only way either row can go. The credentials UI
(`subscriptions/SettingsTab.vue`) renders one card per platform returned by
`/api/platforms`, then looks the credential up by key — so a row whose platform
is unregistered has no card, no Remove button, and no way for the operator to
reach it. `CredentialService.list()` would return it; nothing asks.

The registered set is written out literally instead of importing
`known_platform_keys()`. A migration is a statement about one moment in the
schema's history: if it imported the live registry, retiring a fifth platform
in 2027 would silently change what this 2026 revision did on a fresh database.
The list below is the registry as of 2026-09-21.

## What is deliberately kept

**Every pixiv `Source` row.** The original plan deleted them; the operator's
call on 2026-09-21 was to keep them, and the reason is that `platform` is
stored ONLY on `Source` — neither `Post` nor `ImageRecord` carries it. Both
FKs are `ON DELETE SET NULL`, so a delete would not lose the art, but it would
drop every pixiv image into the gallery's `__unsourced__` bucket and strip the
platform chip off every pixiv post. The rows stay disabled (0097) and their
platform is unregistered, so nothing schedules them, nothing downloads through
them, and `POST /api/sources` will not make another. Keeping them costs
nothing and keeps the attribution that matters: the art already downloaded
from pixiv stays.

Every pixiv `Post` and `ImageRecord` is likewise untouched.

Revision ID: 0102
Revises: 0101
Create Date: 2026-09-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0102"
down_revision: Union[str, None] = "0101"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# services/platforms/__init__.py's PLATFORMS as of this revision. See the
# docstring for why this is a literal and not an import.
_REGISTERED_PLATFORMS = ("patreon", "subscribestar", "hentaifoundry", "discord")


def upgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM credential WHERE platform NOT IN :registered"
        ).bindparams(
            sa.bindparam("registered", value=_REGISTERED_PLATFORMS, expanding=True)
        )
    )
    op.drop_index("ix_pixiv_failed_media_source_id", table_name="pixiv_failed_media")
    op.drop_table("pixiv_failed_media")
    op.drop_index("ix_pixiv_seen_media_source_id", table_name="pixiv_seen_media")
    op.drop_table("pixiv_seen_media")


def downgrade() -> None:
    # The tables come back empty, and the credentials do not come back at all:
    # they were encrypted blobs, this migration does not copy them anywhere,
    # and restoring a live token for a platform FC cannot talk to would only
    # re-create the liability. There is no story backwards.
    op.create_table(
        "pixiv_seen_media",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("filehash", sa.String(length=128), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"],
            name=op.f("fk_pixiv_seen_media_source_id_source"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pixiv_seen_media")),
        sa.UniqueConstraint(
            "source_id", "filehash", name="uq_pixiv_seen_media_source_id",
        ),
    )
    op.create_index(
        op.f("ix_pixiv_seen_media_source_id"), "pixiv_seen_media", ["source_id"],
        unique=False,
    )
    op.create_table(
        "pixiv_failed_media",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("filehash", sa.String(length=128), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"],
            name=op.f("fk_pixiv_failed_media_source_id_source"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pixiv_failed_media")),
        sa.UniqueConstraint(
            "source_id", "filehash", name="uq_pixiv_failed_media_source_id",
        ),
    )
    op.create_index(
        op.f("ix_pixiv_failed_media_source_id"), "pixiv_failed_media", ["source_id"],
        unique=False,
    )
