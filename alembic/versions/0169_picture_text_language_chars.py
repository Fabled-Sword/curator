"""How many letters each picture's language rests on, and every picture's
language asked again through Interpreter's detect.

Interpreter's /v1/detect names a text's language without translating it and
says how many letters the answer rests on. The pictures already asked were
asked through translate, which does not say, so their check is cleared: the
hourly sweep asks them again through detect. Their language stays until then,
so choosing the lead copy is never left without one.

Revision ID: 0169
Revises: 0168
Create Date: 2026-12-05

"""
import sqlalchemy as sa
from alembic import op

revision = "0169"
down_revision = "0168"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("picture_text", sa.Column("language_chars", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE picture_text SET language_checked_at = NULL "
        "WHERE reader = 'ppocr' AND language_checked_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("picture_text", "language_chars")
