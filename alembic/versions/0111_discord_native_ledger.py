"""Discord native ingester ledgers — seen and dead-letter, per source.

Discord moves off gallery-dl onto the native core, which
keeps its memory of what a source has already fetched in these two tables
instead of gallery-dl's archive. Same shape as the SubscribeStar pair.

Revision ID: 0111
Revises: 0110
Create Date: 2026-09-24

"""
import sqlalchemy as sa
from alembic import op

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "discord_seen_media",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("filehash", sa.String(length=128), nullable=False),
        sa.Column("post_id", sa.String(length=64), nullable=True),
        sa.Column(
            "seen_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"],
            name=op.f("fk_discord_seen_media_source_id_source"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discord_seen_media")),
        sa.UniqueConstraint("source_id", "filehash", name="uq_discord_seen_media_source_id"),
    )
    op.create_index(
        op.f("ix_discord_seen_media_source_id"), "discord_seen_media", ["source_id"],
    )
    op.create_table(
        "discord_failed_media",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("filehash", sa.String(length=128), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "first_failed_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column(
            "last_failed_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"],
            name=op.f("fk_discord_failed_media_source_id_source"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discord_failed_media")),
        sa.UniqueConstraint(
            "source_id", "filehash", name="uq_discord_failed_media_source_id",
        ),
    )
    op.create_index(
        op.f("ix_discord_failed_media_source_id"), "discord_failed_media", ["source_id"],
    )


def downgrade():
    op.drop_index(op.f("ix_discord_failed_media_source_id"), table_name="discord_failed_media")
    op.drop_table("discord_failed_media")
    op.drop_index(op.f("ix_discord_seen_media_source_id"), table_name="discord_seen_media")
    op.drop_table("discord_seen_media")
