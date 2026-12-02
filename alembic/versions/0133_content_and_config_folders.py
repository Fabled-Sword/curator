"""The library is /media/content; Curator's working files live under /config.

Stored paths follow the files: library files and attachments move from
/images/ to /media/content/, thumbnails from /images/thumbs/ to
/config/thumbs/, database backups from /images/_backups/ to /config/backups/,
and the import folder from /data/import to /media/import. Rewriting the
import ledger's paths is what keeps files already imported from the import
folder from being imported again.

image_record is rewritten in one UPDATE with its HNSW index dropped and
rebuilt around it. Every rewritten row is a new row version, and each new
version is an insert into every index on the table. Into the HNSW index
that is a graph search per row, which on a library's worth of embeddings is
far slower than building the index once from the finished table.

Revision ID: 0133
Revises: 0132
Create Date: 2026-11-16

"""
import sqlalchemy as sa
from alembic import op

revision = "0133"
down_revision = "0132"
branch_labels = None
depends_on = None

_HNSW_INDEX = "ix_image_record_siglip_hnsw"

# Memory for the HNSW rebuild. The build is much faster when the whole graph
# fits. It runs in one process: a parallel build holds the graph in shared
# memory, and a container's /dev/shm is often far smaller than this. SET
# LOCAL ends with the migration's transaction.
_BUILD_MEMORY = "2GB"

# image_record's two path columns, rewritten together: (column, old, new).
# thumbnail_path's prefix is checked on its own column, so the more specific
# /images/thumbs/ never competes with the library's /images/.
_IMAGE_MOVES = (
    ("thumbnail_path", "/images/thumbs/", "/config/thumbs/"),
    ("path", "/images/", "/media/content/"),
)

# The other tables, one column each: (table, column, old prefix, new prefix).
_MOVES = (
    ("backup_run", "sql_path", "/images/_backups/", "/config/backups/"),
    ("post_attachment", "path", "/images/", "/media/content/"),
    ("import_task", "source_path", "/data/import/", "/media/import/"),
    ("import_batch", "source_path", "/data/import", "/media/import"),
    ("import_settings", "import_scan_path", "/data/import", "/media/import"),
)


def _rewrite(conn, table: str, column: str, old: str, new: str) -> None:
    conn.execute(sa.text(f"""
        UPDATE {table}
        SET {column} = :new || substr({column}, :cut)
        WHERE starts_with({column}, :old)
    """), {"old": old, "new": new, "cut": len(old) + 1})


def _rewrite_image_records(conn, moves) -> None:
    sets, matches, params = [], [], {}
    for i, (column, old, new) in enumerate(moves):
        sets.append(
            f"{column} = CASE WHEN starts_with({column}, :old{i}) "
            f"THEN :new{i} || substr({column}, :cut{i}) ELSE {column} END"
        )
        matches.append(f"starts_with({column}, :old{i})")
        params |= {f"old{i}": old, f"new{i}": new, f"cut{i}": len(old) + 1}
    conn.execute(sa.text(
        f"UPDATE image_record SET {', '.join(sets)} WHERE {' OR '.join(matches)}"
    ), params)


def move_paths(conn, *, reverse: bool = False) -> None:
    """Rewrite every stored path from the old folders to the new ones, or back."""
    image_moves = [
        (column, new, old) if reverse else (column, old, new)
        for column, old, new in _IMAGE_MOVES
    ]
    hnsw = conn.execute(
        sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = :name"),
        {"name": _HNSW_INDEX},
    ).scalar()
    if hnsw:
        conn.execute(sa.text(f"DROP INDEX {_HNSW_INDEX}"))
    _rewrite_image_records(conn, image_moves)
    if hnsw:
        conn.execute(sa.text(f"SET LOCAL maintenance_work_mem = '{_BUILD_MEMORY}'"))
        conn.execute(sa.text("SET LOCAL max_parallel_maintenance_workers = 0"))
        conn.execute(sa.text(hnsw))

    for table, column, old, new in _MOVES:
        if reverse:
            old, new = new, old
        _rewrite(conn, table, column, old, new)


def upgrade() -> None:
    move_paths(op.get_bind())
    op.alter_column("import_settings", "import_scan_path", server_default="/media/import")


def downgrade() -> None:
    op.alter_column("import_settings", "import_scan_path", server_default="/data/import")
    move_paths(op.get_bind(), reverse=True)
