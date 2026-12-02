"""Locked pages in a series: whether a reader sees the pages they can't open
yet (blurred) or the series skips them. A site-wide default in
import_settings, and a per-series choice on the series tag that overrides it
(NULL follows the default).

Revision ID: 0164
Revises: 0163
Create Date: 2026-12-02

"""
import sqlalchemy as sa
from alembic import op

revision = "0164"
down_revision = "0163"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_settings",
        sa.Column(
            "series_show_locked_pages", sa.Boolean(), nullable=False,
            server_default=sa.true(),
        ),
    )
    op.add_column("tag", sa.Column("locked_pages", sa.String(8), nullable=True))
    op.create_check_constraint(
        op.f("ck_tag_locked_pages_choice"), "tag",
        "locked_pages IS NULL OR locked_pages IN ('show', 'skip')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_tag_locked_pages_choice"), "tag", type_="check")
    op.drop_column("tag", "locked_pages")
    op.drop_column("import_settings", "series_show_locked_pages")
