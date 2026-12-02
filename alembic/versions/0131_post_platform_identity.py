"""A post is its platform's post id, within one artist.

post.platform records the platform a post was published on. A post is found
by (artist, platform, post id), whichever subscription or channel it arrived
through, and a partial unique index enforces that. The index holds wherever
the platform is known.

The platform is filled from the post's source, or else from the `category` in
its stored sidecar. Posts filed twice under one identity, for example once
under a subscription and once without one, are merged first. The keeper is
the row with text, then a date, then the lowest id. Each copy's links move to
the keeper: pictures, attachments, file-host links, series suggestions,
teaser links and download events. Where the keeper already holds the same
link, the copy's link is dropped instead. The keeper takes any field it is
missing from a copy. Images are never touched.

Revision ID: 0131
Revises: 0130
Create Date: 2026-11-16

"""
import sqlalchemy as sa
from alembic import op

revision = "0131"
down_revision = "0130"
branch_labels = None
depends_on = None


def _fold(conn, table: str, column: str, others: str, carry: str | None = None) -> None:
    """Move `table`'s rows from merged copies onto their keeper.

    Rows that would then collide on (`column`, `others`) keep one row, the
    keeper's own when it has one, else the lowest id. Before the extra rows are
    deleted, `carry` (a nullable column) is copied onto the surviving row when
    that row has none."""
    conn.execute(sa.text(f"""
        CREATE TEMP TABLE fold_rows AS
        SELECT id, canon FROM (
            SELECT t.id, first_value(t.id) OVER (
                PARTITION BY COALESCE(m.keeper_id, t.{column}), {others}
                ORDER BY (m.loser_id IS NULL) DESC, t.id
            ) AS canon
            FROM {table} t
            LEFT JOIN post_merge m ON m.loser_id = t.{column}
            WHERE t.{column} IN (SELECT keeper_id FROM post_merge
                                 UNION SELECT loser_id FROM post_merge)
        ) ranked
        WHERE id <> canon
    """))
    if carry:
        conn.execute(sa.text(f"""
            UPDATE {table} c SET {carry} = d.{carry}
            FROM fold_rows f JOIN {table} d ON d.id = f.id
            WHERE c.id = f.canon AND c.{carry} IS NULL AND d.{carry} IS NOT NULL
        """))
    conn.execute(sa.text(f"DELETE FROM {table} WHERE id IN (SELECT id FROM fold_rows)"))
    conn.execute(sa.text("DROP TABLE fold_rows"))
    conn.execute(sa.text(f"""
        UPDATE {table} t SET {column} = m.keeper_id
        FROM post_merge m WHERE t.{column} = m.loser_id
    """))


def merge_duplicate_posts(conn) -> int:
    """Fill post.platform and merge posts filed twice under one identity.

    Runs on a plain connection, so a test can call it directly. Returns how
    many copies were merged away."""
    conn.execute(sa.text("""
        UPDATE post p SET platform = s.platform
        FROM source s WHERE s.id = p.source_id
    """))
    conn.execute(sa.text("""
        UPDATE post SET platform = NULLIF(raw_metadata::jsonb ->> 'category', '')
        WHERE platform IS NULL AND raw_metadata IS NOT NULL
          AND jsonb_typeof(raw_metadata::jsonb) = 'object'
    """))

    conn.execute(sa.text("""
        CREATE TEMP TABLE post_merge AS
        SELECT id AS loser_id, keeper_id FROM (
            SELECT id, first_value(id) OVER (
                PARTITION BY artist_id, platform, external_post_id
                ORDER BY (COALESCE(description, '') = ''), (post_date IS NULL), id
            ) AS keeper_id
            FROM post WHERE platform IS NOT NULL
        ) ranked
        WHERE id <> keeper_id
    """))

    # The keeper takes what it is missing from a copy.
    conn.execute(sa.text("""
        UPDATE post k SET
            post_url = COALESCE(k.post_url, l.post_url),
            post_title = COALESCE(NULLIF(k.post_title, ''), l.post_title),
            post_date = COALESCE(k.post_date, l.post_date),
            description = COALESCE(NULLIF(k.description, ''), l.description),
            raw_metadata = COALESCE(k.raw_metadata, l.raw_metadata),
            attachment_count = COALESCE(k.attachment_count, l.attachment_count),
            absorbed_by_post_id = COALESCE(k.absorbed_by_post_id, l.absorbed_by_post_id)
        FROM post_merge m JOIN post l ON l.id = m.loser_id
        WHERE k.id = m.keeper_id
    """))

    # Attachments first: a copy's attachment that repeats one of the keeper's
    # (same sha256) is dropped, so the pictures and links that name it are
    # moved to the attachment that stays.
    conn.execute(sa.text("""
        CREATE TEMP TABLE att_merge AS
        SELECT id AS loser_att, canon AS keeper_att FROM (
            SELECT a.id, first_value(a.id) OVER (
                PARTITION BY COALESCE(m.keeper_id, a.post_id), a.sha256
                ORDER BY (m.loser_id IS NULL) DESC, a.id
            ) AS canon
            FROM post_attachment a
            LEFT JOIN post_merge m ON m.loser_id = a.post_id
            WHERE a.post_id IN (SELECT keeper_id FROM post_merge
                                UNION SELECT loser_id FROM post_merge)
        ) ranked
        WHERE id <> canon
    """))
    conn.execute(sa.text("""
        UPDATE image_provenance p SET from_attachment_id = a.keeper_att
        FROM att_merge a WHERE p.from_attachment_id = a.loser_att
    """))
    conn.execute(sa.text("""
        UPDATE external_link e SET attachment_id = a.keeper_att
        FROM att_merge a WHERE e.attachment_id = a.loser_att
    """))
    conn.execute(sa.text(
        "DELETE FROM post_attachment WHERE id IN (SELECT loser_att FROM att_merge)"
    ))
    conn.execute(sa.text("DROP TABLE att_merge"))
    conn.execute(sa.text("""
        UPDATE post_attachment a SET post_id = m.keeper_id
        FROM post_merge m WHERE a.post_id = m.loser_id
    """))

    _fold(conn, "image_provenance", "post_id", "image_record_id", carry="from_attachment_id")
    _fold(conn, "external_link", "post_id", "url")
    _fold(conn, "series_suggestion", "post_id", "series_tag_id")
    # Revision 0132 drops this table, so a schema past it has nothing to fold.
    if conn.execute(sa.text("SELECT to_regclass('post_association')")).scalar():
        _fold(conn, "post_association", "announcement_post_id", "payload_post_id")
        _fold(conn, "post_association", "payload_post_id", "announcement_post_id")
        conn.execute(sa.text(
            "DELETE FROM post_association WHERE announcement_post_id = payload_post_id"
        ))

    conn.execute(sa.text("""
        UPDATE image_record r SET primary_post_id = m.keeper_id
        FROM post_merge m WHERE r.primary_post_id = m.loser_id
    """))
    conn.execute(sa.text("""
        UPDATE download_event d SET post_id = m.keeper_id
        FROM post_merge m WHERE d.post_id = m.loser_id
    """))
    conn.execute(sa.text("""
        UPDATE post p SET absorbed_by_post_id = m.keeper_id
        FROM post_merge m WHERE p.absorbed_by_post_id = m.loser_id
    """))
    conn.execute(sa.text("""
        UPDATE post p SET absorbed_by_post_id = NULL
        WHERE absorbed_by_post_id = id
    """))

    merged = conn.execute(sa.text(
        "DELETE FROM post WHERE id IN (SELECT loser_id FROM post_merge)"
    )).rowcount
    conn.execute(sa.text("DROP TABLE post_merge"))
    return merged


def upgrade() -> None:
    op.add_column("post", sa.Column("platform", sa.String(64), nullable=True))
    merge_duplicate_posts(op.get_bind())

    op.create_index(
        "uq_post_artist_platform_external_id", "post",
        ["artist_id", "platform", "external_post_id"],
        unique=True, postgresql_where=sa.text("platform IS NOT NULL"),
    )
    # A post with no source was unique by (artist, post id) alone. Where the
    # platform is known the identity above replaces that, so one artist can
    # hold the same id on two platforms.
    op.drop_index("uq_post_artist_external_id_null_source", table_name="post")
    op.create_index(
        "uq_post_artist_external_id_null_source", "post",
        ["artist_id", "external_post_id"], unique=True,
        postgresql_where=sa.text("source_id IS NULL AND platform IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_post_artist_external_id_null_source", table_name="post")
    op.create_index(
        "uq_post_artist_external_id_null_source", "post",
        ["artist_id", "external_post_id"], unique=True,
        postgresql_where=sa.text("source_id IS NULL"),
    )
    op.drop_index("uq_post_artist_platform_external_id", table_name="post")
    op.drop_column("post", "platform")
