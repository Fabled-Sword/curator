"""Saved searches belong to the account that saved them.

Revision ID: 0152
Revises: 0151
Create Date: 2026-11-26

Existing searches go to the first admin. On an install with no account yet
they stay unowned, and the first account made takes them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0152"
down_revision = "0151"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "saved_search",
        sa.Column(
            "user_id", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
        ),
    )
    op.execute(
        "UPDATE saved_search SET user_id = ("
        "SELECT id FROM user_account WHERE role = 'admin' "
        "ORDER BY created_at, id LIMIT 1)"
    )
    op.drop_index("uq_saved_search_name", table_name="saved_search")
    op.create_index(
        "uq_saved_search_owner_name", "saved_search",
        ["user_id", sa.text("lower(name)")], unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_saved_search_owner_name", table_name="saved_search")
    op.drop_column("saved_search", "user_id")
    op.create_index(
        "uq_saved_search_name", "saved_search", [sa.text("lower(name)")], unique=True,
    )
