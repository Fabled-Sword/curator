"""ImageRecord — the gallery's primary entity.

ML fields and thumbnails are columns of the record itself, filled in by the
import and ML tasks after the row exists. The SigLIP embedding column uses pgvector's Vector
type — pgvector extension is enabled in the initial migration.
"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

ORIGIN_CHOICES = ("downloaded", "imported_filesystem", "uploaded")


class ImageRecord(Base):
    __tablename__ = "image_record"


    __table_args__ = (
        # alembic 0001. The database enforces sha256 uniqueness with a
        # CONSTRAINT and carries a SEPARATE non-unique btree index; the model
        # said `unique=True, index=True`, which collapses both into a single
        # UNIQUE index under a different name. Same guarantee either way, but
        # not the same objects, so autogenerate saw a drop and an add.
        UniqueConstraint("sha256", name="uq_image_record_sha256"),
        # alembic 0036, and the last thing in this schema that lived only in a
        # migration. SQLAlchemy CAN express an hnsw index with an operator
        # class, so there is no reason for it to be invisible to the models —
        # and its absence was the quietest failure of the lot: everything
        # works, similarity search just silently stops using an index.
        Index(
            "ix_image_record_siglip_hnsw",
            "siglip_embedding",
            postgresql_using="hnsw",
            postgresql_ops={"siglip_embedding": "vector_cosine_ops"},
        ),
        # alembic 0035/0071: the date-ordered browse indexes.
        Index("ix_image_record_effective_date", text("effective_date DESC"), text("id DESC")),
        Index("ix_image_record_earliest_post_date", text("earliest_post_date DESC"), text("id DESC")),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # On-disk identity
    path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # Neither unique= nor index=: uq_image_record_sha256 in __table_args__
    # above creates its own index, and the separate ix_image_record_sha256
    # that 0001 also built was an exact duplicate of it — dropped in 0089.
    # Lookups by sha256 use the constraint's index.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # 64 hex chars = the 256-bit hash utils.phash emits at hash_size=16. Was
    # String(32) (64-bit) until migration 0098; the narrow column was the
    # reason for the undersized hash, and the undersized hash was collapsing
    # variant artwork into one record.
    phash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime: Mapped[str] = mapped_column(String(64), nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Video container duration (seconds); NULL for images. The Tier-1 video
    # near-dup key: two videos of the same artist with matching duration
    # (+ aspect) are the same content across re-encodes — dedup like image pHash.
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Integrity verification status. verify_integrity fills it in; import leaves rows at 'unknown'.
    # Values: 'unknown' (default), 'ok', 'corrupt', 'failed_verification'.
    integrity_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", index=True,
        server_default="unknown",
    )

    # Thumbnail (filled in by the thumbnail task)
    thumbnail_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Source provenance for downloaded media. `source_url` is the
    # CDN/origin URL the file was fetched from (debugging + future re-fetch).
    # `source_filehash` is the URL's 32-hex CDN identity segment
    # (utils.paths.filehash_from_url) — the JOIN KEY that maps a post body's
    # inline `<img src=CDN>` back to this local copy so the rendered body serves
    # our stored image instead of hotlinking the public source. Indexed for the
    # render-time lookup. NULL for filesystem-imported / pre-Phase-2 rows.
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_filehash: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    # The platform's own id for the file where its URL carries no filehash
    # (SubscribeStar's upload id, Discord's attachment id), from the sidecar's
    # `media_id`. A SubscribeStar post's text names each picture by that id,
    # so it is how the rendered body finds this copy. Indexed for that lookup.
    source_media_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )

    # Never shown to an account without `curate`, whatever releases its
    # artist, collections or posts have (services/visibility.py). Set from the
    # picture's menu or the selection bar.
    kept_from_viewers: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )

    # Origin / provenance pointers
    origin: Mapped[str] = mapped_column(Enum(*ORIGIN_CHOICES, name="origin_enum"), nullable=False)
    primary_post_id: Mapped[int | None] = mapped_column(
        ForeignKey("post.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Canonical per-image artist (the single source of truth
    # for attribution; provenance posts remain lineage detail).
    # FK named explicitly: the naming convention renders this
    # `fk_image_record_artist_id_artist`, but alembic 0008 created it as
    # `fk_image_record_artist_id`.
    artist_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "artist.id", ondelete="SET NULL", name="fk_image_record_artist_id"
        ),
        nullable=True,
        index=True,
    )

    # ML fields (populated by the ml-worker / GPU agent). 1152 = SigLIP-so400m
    # embedding dim; siglip_model_version stamps which model produced it (so an
    # operator model swap can re-embed the stale rows). A different-dim
    # model would need a column-width migration.
    siglip_embedding: Mapped[list[float] | None] = mapped_column(Vector(1152), nullable=True)
    siglip_model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Denormalized gallery sort key = COALESCE(primary post's post_date,
    # created_at) (alembic 0035). The gallery used to compute this as a
    # COALESCE across the Post outer join on every /scroll, which can't use
    # an index and re-sorted a large slice of the library per page (×10 with
    # the old serial batching). Materializing it lets the cursor scroll read
    # ix_image_record_effective_date directly. Maintained by the importer
    # (services/importer.py _apply_sidecar) when a primary post with a date
    # is linked; plain inserts keep the created_at-equivalent server default.
    effective_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Denormalized ORIGINAL-publish sort key (alembic 0071) = MIN(post_date)
    # across ALL of the image's provenance posts, else created_at. effective_date
    # above keys off the PRIMARY post (often the repost/download the file came
    # from); this keys off the earliest publish across EVERY post the image
    # appears in, so the gallery can sort by when content was first posted rather
    # than when it was downloaded. Maintained by
    # services/importer.py, recomputed whenever a dated post is linked.
    earliest_post_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
