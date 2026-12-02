"""Head crops: the CCIP embedding of each head the anatomy detector finds, kept
as an image_region of kind 'head' next to the picture's figures.

The character matcher compares a picture's heads with each character's head
references and its figures with its figure references, and takes the better
score (services/ml/ccip.py). A new picture's region pass embeds its heads in
the same pass. The GPU agent's 'heads' job fills them in for pictures whose
region pass ran before heads were embedded: the lease hands the agent the
picture's head boxes, and the agent returns one CCIP vector per box.
"""

from typing import Any

from sqlalchemy import delete, exists, func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import GpuJob, ImageRecord, ImageRegion
from ...models.image_region import CCIP_DIM
from .ccip import HEAD_KIND

HEADS_TASK = "heads"

# The anatomy detector's head classes: a human head and the animal heads.
HEAD_LABELS = (
    "head", "hcat", "hrabb", "hbear", "hdrago", "hhorse", "hbird", "hpony", "hfox",
)
_HEAD_DETECTORS = tuple(f"booru:{label}" for label in HEAD_LABELS)


def _is_head_box():
    """A still picture's head box from the anatomy detector (a concept region)."""
    return (
        ImageRegion.kind == "concept",
        ImageRegion.detector_version.in_(_HEAD_DETECTORS),
        ImageRegion.frame_time.is_(None),
    )


async def heads_for(session: AsyncSession, image_ids: list[int]) -> dict[int, list[dict]]:
    """Each picture's still-image head boxes as {region_id, bbox, label}."""
    if not image_ids:
        return {}
    rows = (
        await session.execute(
            select(
                ImageRegion.image_record_id, ImageRegion.id, ImageRegion.detector_version,
                ImageRegion.rx, ImageRegion.ry, ImageRegion.rw, ImageRegion.rh,
            )
            .where(ImageRegion.image_record_id.in_(image_ids), *_is_head_box())
            .order_by(ImageRegion.id)
        )
    ).all()
    out: dict[int, list[dict]] = {}
    for iid, rid, dv, rx, ry, rw, rh in rows:
        out.setdefault(iid, []).append({
            "region_id": rid, "bbox": [rx, ry, rw, rh], "label": dv.split(":", 1)[1],
        })
    return out


def _clean(head: dict[str, Any]) -> dict[str, Any] | None:
    """One submitted head as region column values, or None when it is malformed."""
    try:
        rx, ry, rw, rh = (float(v) for v in head["bbox"])
        vec = [float(v) for v in head["ccip_embedding"]]
        label = str(head["label"])
    except (KeyError, TypeError, ValueError):
        return None
    if len(vec) != CCIP_DIM or label not in HEAD_LABELS:
        return None
    return {
        "rx": rx, "ry": ry, "rw": rw, "rh": rh, "ccip_embedding": vec,
        "detector_version": f"booru:{label}",
        "embedding_version": (str(head["embedding_version"])[:128]
                              if head.get("embedding_version") else None),
    }


async def replace_head_regions(
    session: AsyncSession, image_id: int, heads: list[dict]
) -> int:
    """Replace the still picture's head regions with `heads`; returns the
    number stored. The picture's other regions are left alone."""
    rows = [r for r in (_clean(h) for h in heads) if r is not None]
    await session.execute(
        delete(ImageRegion).where(
            ImageRegion.image_record_id == image_id,
            ImageRegion.kind == HEAD_KIND,
            ImageRegion.frame_time.is_(None),
        )
    )
    for r in rows:
        session.add(ImageRegion(image_record_id=image_id, kind=HEAD_KIND, **r))
    return len(rows)


def enqueue_statement():
    """INSERT…SELECT queuing a 'heads' job for every still picture with a head
    box, no head region yet, and no heads job before."""
    has_box = exists().where(ImageRegion.image_record_id == ImageRecord.id, *_is_head_box())
    has_head = exists().where(
        ImageRegion.image_record_id == ImageRecord.id, ImageRegion.kind == HEAD_KIND,
    )
    already = exists().where(
        GpuJob.image_record_id == ImageRecord.id, GpuJob.task == HEADS_TASK,
    )
    sel = (
        select(ImageRecord.id, literal(HEADS_TASK), literal("pending"))
        .where(~func.coalesce(ImageRecord.mime, "").startswith("video/"))
        .where(has_box)
        .where(~has_head)
        .where(~already)
    )
    return (
        insert(GpuJob)
        .from_select(["image_record_id", "task", "status"], sel)
        .returning(GpuJob.id)
    )
