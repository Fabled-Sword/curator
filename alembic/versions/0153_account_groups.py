"""Groups of accounts, and the groups an invite's account joins.

Revision ID: 0153
Revises: 0152
Create Date: 2026-11-26

"""
import sqlalchemy as sa
from alembic import op

revision = "0153"
down_revision = "0152"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_group",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index(
        "uq_account_group_name", "account_group", [sa.text("lower(name)")], unique=True,
    )
    op.create_table(
        "account_group_member",
        sa.Column("group_id", sa.Integer(),
                  sa.ForeignKey("account_group.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index(
        "ix_account_group_member_user", "account_group_member", ["user_id", "group_id"],
    )
    op.create_table(
        "user_invite_group",
        sa.Column("invite_id", sa.Integer(),
                  sa.ForeignKey("user_invite.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("group_id", sa.Integer(),
                  sa.ForeignKey("account_group.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("user_invite_group")
    op.drop_index("ix_account_group_member_user", table_name="account_group_member")
    op.drop_table("account_group_member")
    op.drop_index("uq_account_group_name", table_name="account_group")
    op.drop_table("account_group")
