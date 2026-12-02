"""The import folder defaults to /data/import.

Curator's data folder is mounted once at /data and holds images/, import/ and
models/, so a hard link from the import folder into the library stays inside
one mount. A new install's import folder setting starts at /data/import. An
existing setting is left as it is; change it under Settings → Import folder
when the stack moves to the /data mount.

Revision ID: 0130
Revises: 0129
Create Date: 2026-11-15

"""
from alembic import op

revision = "0130"
down_revision = "0129"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("import_settings", "import_scan_path", server_default="/data/import")


def downgrade() -> None:
    op.alter_column("import_settings", "import_scan_path", server_default="/import")
