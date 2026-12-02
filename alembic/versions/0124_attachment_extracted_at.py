"""When an archive attachment's contents were last checked.

post_attachment.extracted_at is set each time the importer or the Re-extract
action looks inside an archive: its members imported, or the archive kept
whole as a software build or a rejected file. Re-extract passes over an
archive that carries it, which is the only record of that for an archive with
no post (its members' provenance rows need a post to hang on).

Revision ID: 0124
Revises: 0123
Create Date: 2026-11-09

"""
import sqlalchemy as sa
from alembic import op

revision = "0124"
down_revision = "0123"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("post_attachment", sa.Column(
        "extracted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("post_attachment", "extracted_at")
