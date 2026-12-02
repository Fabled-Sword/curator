"""Accounts, sign-in sessions, invites, and the sign-in settings row.

Revision ID: 0150
Revises: 0149
Create Date: 2026-11-25

"""
import sqlalchemy as sa
from alembic import op

revision = "0150"
down_revision = "0149"
branch_labels = None
depends_on = None

_ROLE_CHECK = "role IN ('admin', 'editor', 'viewer')"


def upgrade() -> None:
    op.create_table(
        "auth_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("trusted_proxy_hops", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("setup_window_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.CheckConstraint("id = 1", name="ck_auth_settings_singleton"),
    )
    op.execute("INSERT INTO auth_settings (id) VALUES (1)")

    op.create_table(
        "user_account",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("can_tag", sa.Boolean(), nullable=True),
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_signed_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_ROLE_CHECK, name="ck_user_account_role"),
    )
    op.create_index(
        "uq_user_account_username", "user_account", [sa.text("lower(username)")], unique=True,
    )

    op.create_table(
        "user_session",
        sa.Column("token_sha256", sa.String(64), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_session_user_id", "user_session", ["user_id"])

    op.create_table(
        "user_invite",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "created_by", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "used_by", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.CheckConstraint(_ROLE_CHECK, name="ck_user_invite_role"),
    )


def downgrade() -> None:
    op.drop_table("user_invite")
    op.drop_index("ix_user_session_user_id", table_name="user_session")
    op.drop_table("user_session")
    op.drop_index("uq_user_account_username", table_name="user_account")
    op.drop_table("user_account")
    op.drop_table("auth_settings")
