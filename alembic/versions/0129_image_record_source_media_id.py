"""Keep the platform's own id for a file on its image.

image_record.source_media_id holds a sidecar's `media_id`: the id a platform
gives a file whose URL carries no filehash (SubscribeStar's upload id). A
SubscribeStar post's text names each picture by that id, so the rendered post
finds its stored copy by it. Indexed for that lookup. Existing rows stay NULL
until a deep scan or a rewritten sidecar re-applies their sidecar.

Revision ID: 0129
Revises: 0128
Create Date: 2026-11-15

"""
import sqlalchemy as sa
from alembic import op

revision = "0129"
down_revision = "0128"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("image_record", sa.Column(
        "source_media_id", sa.String(64), nullable=True))
    op.create_index(
        op.f("ix_image_record_source_media_id"), "image_record",
        ["source_media_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_image_record_source_media_id"), table_name="image_record")
    op.drop_column("image_record", "source_media_id")
