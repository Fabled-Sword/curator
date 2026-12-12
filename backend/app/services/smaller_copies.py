"""Smaller copies already in the library: which picture of a copy group
(image_variant) is a smaller copy of the group's largest, by the check import
uses for near-duplicates.

Import refuses a smaller copy of a picture it already holds, and replaces a
smaller one it holds with a larger arrival. Copies imported before that check
stay in the library until a `smaller_copies` library audit finds them here and
the operator, having reviewed each pair, applies it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, aliased

from ..models import ImageRecord, ImageVariant, SmallerCopyPair
from ..utils.phash import Prints, detail_diff, prints_path, same_picture
from .cleanup_service import delete_images
from .gallery_service import image_url, thumbnail_url

# A file whose check found it damaged is never a keeper, and is left for the
# integrity screen rather than offered as a copy.
_DAMAGED = ("corrupt", "failed_verification")


@dataclass(frozen=True)
class Member:
    id: int
    path: str
    width: int | None
    height: int | None
    size_bytes: int
    mime: str

    @property
    def area(self) -> int:
        return (self.width or 0) * (self.height or 0)


@dataclass(frozen=True)
class Pair:
    copy_id: int
    keeper_id: int
    detail: float


def _still(m: Member) -> bool:
    """A still picture with known dimensions. A GIF is left out: its first
    frame says nothing about the rest of an animation."""
    return m.mime.startswith("image/") and m.mime != "image/gif" and m.area > 0


def pairs_in_group(
    members: Iterable[Member],
    prints_of: Callable[[Member], Prints | None] = lambda m: prints_path(Path(m.path)),
) -> list[Pair]:
    """The smaller copies in one copy group, each paired with the group's
    largest still picture (more pixels, then more bytes, then the earlier
    record). A member counts only when it has fewer pixels than the keeper and
    `same_picture` holds between them: the fingerprints match and no detail
    square differs, or stands out from the rest, past its limit, so a
    translation, an edit or a crop stays out. Members of the keeper's own size are not smaller copies."""
    stills = [m for m in members if _still(m)]
    if len(stills) < 2:
        return []
    keeper = max(stills, key=lambda m: (m.area, m.size_bytes, -m.id))
    smaller = [m for m in stills if m.area < keeper.area]
    if not smaller:
        return []
    keeper_prints = prints_of(keeper)
    if keeper_prints is None:
        return []
    found = []
    for m in smaller:
        copy_prints = prints_of(m)
        if not same_picture(copy_prints, keeper_prints):
            continue
        measured = detail_diff(copy_prints.detail, keeper_prints.detail)
        found.append(Pair(copy_id=m.id, keeper_id=keeper.id, detail=round(measured, 1)))
    return found


def group_leads(session: Session, *, after: int, limit: int) -> list[int]:
    """The next `limit` copy groups' leads after `after`, in id order: the
    keyset a scan resumes from."""
    return list(session.execute(
        select(ImageVariant.lead_id).distinct()
        .where(ImageVariant.lead_id > after)
        .order_by(ImageVariant.lead_id)
        .limit(limit)
    ).scalars())


def group_members(session: Session, lead_ids: list[int]) -> dict[int, list[Member]]:
    """Each group's pictures, its lead included, leaving out damaged files."""
    links = session.execute(
        select(ImageVariant.lead_id, ImageVariant.image_id)
        .where(ImageVariant.lead_id.in_(lead_ids))
    ).all()
    group_of = {lead: lead for lead in lead_ids}
    group_of.update({image: lead for lead, image in links})
    rows = session.execute(
        select(
            ImageRecord.id, ImageRecord.path, ImageRecord.width, ImageRecord.height,
            ImageRecord.size_bytes, ImageRecord.mime,
        )
        .where(ImageRecord.id.in_(list(group_of)))
        .where(ImageRecord.integrity_status.not_in(_DAMAGED))
    ).all()
    groups: dict[int, list[Member]] = {lead: [] for lead in lead_ids}
    for r in rows:
        groups[group_of[r.id]].append(Member(*r))
    return groups


# --- Merge: the keeper takes a smaller copy's place --------------------------

# Link tables whose rows say something about the picture rather than about one
# file: the keeper gains each row the copy had and it lacked. Each row is
# (table, its picture column, the other columns copied as they are).
_UNION = (
    ("image_tag", "image_record_id", ("tag_id", "source", "created_at")),
    ("tag_positive_confirmation", "image_record_id", ("tag_id", "confirmed_at")),
    ("tag_suggestion_rejection", "image_record_id", ("tag_id",)),
    ("sidecar_tag", "image_record_id", ("source", "name")),
    ("sidecar_tag_rejection", "image_record_id", ("key",)),
    ("collection_image", "image_record_id", ("collection_id", "added_at")),
)

# Rows that place the picture somewhere one picture may sit only once: the
# copy's row moves to the keeper unless the keeper already sits there. Each is
# (table, picture column, the column that names the place, or None when the
# picture may sit in only one place in the whole table).
_MOVE = (
    ("image_provenance", "image_record_id", "post_id"),
    ("release_post_image", "image_id", "release_post_id"),
    ("series_page", "image_id", None),
)

# Columns that point at one picture: those pointing at the copy point at the
# keeper instead.
_REPOINT = (
    ("series_progress", "image_id"),
    ("release_post", "cover_image_id"),
    ("artist", "banner_image_id"),
    ("artist", "avatar_image_id"),
    ("import_task", "result_image_id"),
)


def merge_into_keeper(session: Session, *, copy_id: int, keeper_id: int) -> None:
    """Give `keeper_id` everything `copy_id` holds as a picture, so deleting
    the copy afterwards takes nothing away from a post, a series, a release,
    a collection or a tag. What the copy holds as a file (its regions, its
    read text, its embeddings and guesses, its GPU jobs, its variant row) is
    not moved: the keeper has its own.

    The keeper also takes the copy's primary post when it has none, the earlier
    of the two first-posted dates, and stays kept from viewers if either was:
    a picture hidden from viewers is never shown again by a cleanup."""
    ids = {"copy": copy_id, "keeper": keeper_id}
    for table, col, others in _UNION:
        cols = ", ".join(others)
        session.execute(text(
            f"INSERT INTO {table} ({col}, {cols}) "
            f"SELECT :keeper, {cols} FROM {table} WHERE {col} = :copy "
            "ON CONFLICT DO NOTHING"
        ), ids)
    for table, col, place in _MOVE:
        if place is None:
            taken = f"EXISTS (SELECT 1 FROM {table} WHERE {col} = :keeper)"
        else:
            taken = (f"{place} IN (SELECT {place} FROM {table} WHERE {col} = :keeper)")
        session.execute(text(
            f"UPDATE {table} SET {col} = :keeper WHERE {col} = :copy AND NOT {taken}"
        ), ids)
    for table, col in _REPOINT:
        session.execute(text(f"UPDATE {table} SET {col} = :keeper WHERE {col} = :copy"), ids)
    session.execute(text(
        "UPDATE image_record k SET "
        "primary_post_id = COALESCE(k.primary_post_id, c.primary_post_id), "
        "effective_date = CASE WHEN k.primary_post_id IS NULL AND c.primary_post_id IS NOT NULL "
        "THEN c.effective_date ELSE k.effective_date END, "
        "earliest_post_date = LEAST(k.earliest_post_date, c.earliest_post_date), "
        "kept_from_viewers = k.kept_from_viewers OR c.kept_from_viewers "
        "FROM image_record c WHERE k.id = :keeper AND c.id = :copy"
    ), ids)


def apply_pairs(
    session: Session, *, audit_id: int, content_root: Path, after: int,
    should_stop: Callable[[], bool] = lambda: False,
) -> tuple[dict, int, bool]:
    """Apply a `smaller_copies` audit's pairs after copy id `after`, in copy
    id order: each pair not marked keep whose two files are both still on disk
    is merged into its keeper, then the copy is deleted with its files, and
    the pair commits on its own (a stop part-way leaves whole merges behind).
    A pair whose copy or keeper has gone missing since the scan is skipped.

    Returns (counts, the last copy id handled, whether every pair is done).
    `should_stop` is asked between pairs, so a caller can time-box the work
    and resume from the returned id."""
    pairs = session.execute(
        select(SmallerCopyPair.copy_id, SmallerCopyPair.keeper_id)
        .where(SmallerCopyPair.audit_id == audit_id)
        .where(SmallerCopyPair.keep.is_(False))
        .where(SmallerCopyPair.copy_id > after)
        .order_by(SmallerCopyPair.copy_id)
    ).all()
    counts = {"merged": 0, "skipped": 0, "freed_bytes": 0}
    last = after
    for copy_id, keeper_id in pairs:
        if should_stop():
            return counts, last, False
        last = copy_id
        files = {r.id: r for r in session.execute(
            select(ImageRecord.id, ImageRecord.path, ImageRecord.size_bytes)
            .where(ImageRecord.id.in_((copy_id, keeper_id)))
        ).all()}
        if len(files) < 2 or not all(Path(r.path).is_file() for r in files.values()):
            counts["skipped"] += 1
            continue
        merge_into_keeper(session, copy_id=copy_id, keeper_id=keeper_id)
        delete_images(session, image_ids=[copy_id], content_root=content_root)
        counts["merged"] += 1
        counts["freed_bytes"] += files[copy_id].size_bytes
    return counts, last, True


def review_counts(session: Session, *, audit_id: int) -> dict:
    """What applying the run would do now: the pairs to merge (not marked
    keep), the space their copies take, and the pairs marked keep."""
    row = session.execute(
        select(
            func.count().filter(SmallerCopyPair.keep.is_(False)),
            func.coalesce(func.sum(ImageRecord.size_bytes).filter(
                SmallerCopyPair.keep.is_(False)), 0),
            func.count().filter(SmallerCopyPair.keep.is_(True)),
        )
        .select_from(SmallerCopyPair)
        .join(ImageRecord, ImageRecord.id == SmallerCopyPair.copy_id)
        .where(SmallerCopyPair.audit_id == audit_id)
    ).one()
    return {"to_merge": row[0], "bytes": int(row[1]), "kept": row[2]}


# --- Review -----------------------------------------------------------------

def list_pairs(session: Session, *, audit_id: int, offset: int, limit: int) -> list[dict]:
    """One page of a run's pairs for review, the least alike first (highest
    detail difference), so the pairs most worth a look lead. Each side
    carries what the review shows: dimensions, size, type and its files."""
    copy, keeper = aliased(ImageRecord), aliased(ImageRecord)
    rows = session.execute(
        select(SmallerCopyPair.detail, SmallerCopyPair.keep, copy, keeper)
        .join(copy, copy.id == SmallerCopyPair.copy_id)
        .join(keeper, keeper.id == SmallerCopyPair.keeper_id)
        .where(SmallerCopyPair.audit_id == audit_id)
        .order_by(SmallerCopyPair.detail.desc(), SmallerCopyPair.copy_id)
        .offset(offset).limit(limit)
    ).all()

    def side(img: ImageRecord) -> dict:
        return {
            "id": img.id, "width": img.width, "height": img.height,
            "size_bytes": img.size_bytes, "mime": img.mime,
            "image_url": image_url(img.path),
            "thumbnail_url": thumbnail_url(img.thumbnail_path, img.sha256, img.mime),
        }

    return [
        {"detail": d, "keep": k, "copy": side(c), "keeper": side(kp)}
        for d, k, c, kp in rows
    ]


def set_keep(
    session: Session, *, audit_id: int, keep: bool, copy_ids: list[int] | None,
) -> int:
    """Mark pairs of a run kept (the copy stays when the run is applied) or
    not. `copy_ids` None marks every pair of the run. Returns rows changed."""
    stmt = (
        update(SmallerCopyPair)
        .where(SmallerCopyPair.audit_id == audit_id)
        .where(SmallerCopyPair.keep.is_not(keep))
        .values(keep=keep)
    )
    if copy_ids is not None:
        stmt = stmt.where(SmallerCopyPair.copy_id.in_(copy_ids))
    return session.execute(stmt).rowcount or 0
