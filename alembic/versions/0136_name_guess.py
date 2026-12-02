"""Character and series names an anime tagger guessed for a picture and each
figure in it, kept apart from the picture's tags.

Revision ID: 0136
Revises: 0135
Create Date: 2026-11-19

"""
import sqlalchemy as sa
from alembic import op

revision = "0136"
down_revision = "0135"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "name_guess",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_record_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False),
        sa.Column("region_id", sa.Integer(),
                  sa.ForeignKey("image_region.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rx", sa.Float(), nullable=True),
        sa.Column("ry", sa.Float(), nullable=True),
        sa.Column("rw", sa.Float(), nullable=True),
        sa.Column("rh", sa.Float(), nullable=True),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_name_guess_image_model", "name_guess",
                    ["image_record_id", "model"])
    op.create_index("ix_name_guess_name", "name_guess", ["name"])


def downgrade() -> None:
    op.drop_index("ix_name_guess_name", table_name="name_guess")
    op.drop_index("ix_name_guess_image_model", table_name="name_guess")
    op.drop_table("name_guess")
