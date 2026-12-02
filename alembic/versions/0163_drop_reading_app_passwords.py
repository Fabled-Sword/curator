"""Drop the reading-app password table: Curator has no OPDS feed, and the
series reader in the browser is the only reader.

Revision ID: 0163
Revises: 0162
Create Date: 2026-12-02

"""
import sqlalchemy as sa
from alembic import op

revision = "0163"
down_revision = "0162"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("reading_app_password")


def downgrade() -> None:
    op.create_table(
        "reading_app_password",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_sha256", name="uq_reading_app_password_token_sha256"),
    )
    op.create_index(
        "ix_reading_app_password_account_id", "reading_app_password", ["account_id"],
    )
