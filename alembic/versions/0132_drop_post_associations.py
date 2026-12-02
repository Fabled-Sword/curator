"""Curator no longer matches teaser posts to the drops they announce.

A post is source information on an image: its title, text, date and link,
shown in the image panel and as the gallery filtered to that post. The
teaser-to-drop links and the settings that tuned the matcher are dropped.

Revision ID: 0132
Revises: 0131
Create Date: 2026-11-16

"""
import sqlalchemy as sa
from alembic import op

revision = "0132"
down_revision = "0131"
branch_labels = None
depends_on = None

_SETTINGS = (
    ("discord_link_enabled", sa.Boolean(), "true"),
    ("discord_link_threshold", sa.Float(), "0.60"),
    ("discord_link_window_hours", sa.Float(), "24"),
    ("discord_link_auto", sa.Boolean(), "true"),
    ("discord_link_fold_hours", sa.Float(), "24"),
    ("discord_family_window_days", sa.Float(), "60"),
)


def upgrade() -> None:
    op.drop_table("post_association")
    for name, _type, _default in _SETTINGS:
        op.drop_column("import_settings", name)


def downgrade() -> None:
    for name, type_, default in _SETTINGS:
        op.add_column("import_settings", sa.Column(
            name, type_, nullable=False, server_default=default,
        ))
    op.create_table(
        "post_association",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("announcement_post_id", sa.Integer(),
                  sa.ForeignKey("post.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload_post_id", sa.Integer(),
                  sa.ForeignKey("post.id", ondelete="CASCADE"), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("signals", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("linked_by", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("announcement_post_id", "payload_post_id",
                            name="uq_post_association_pair"),
    )
    for col in ("announcement_post_id", "payload_post_id", "status"):
        op.create_index(f"ix_post_association_{col}", "post_association", [col])
