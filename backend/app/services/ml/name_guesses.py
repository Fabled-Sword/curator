"""Name guesses: the GPU agent's 'names' task runs anime taggers on a picture
and on each figure in it, and stores the character and series names they
guess in `name_guess`.

The guesses only ever reach a person as suggestions. Training, character
references, auto-apply and retraction never read them, so a tagger that is
wrong about a character cannot tag anything or teach the matcher.

A job is queued per picture. The lease hands the agent the picture's figure
boxes (from the 'ccip' pass), so each guess is tied to the same figure the
character matcher sees.
"""

from typing import Any

from sqlalchemy import delete, exists, func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from ...models import GpuJob, ImageRecord, ImageRegion, NameGuess, Tag, TagKind, image_tag
from ...models.name_guess import NAME_CATEGORIES
from .ccip import _positive_char_tag

NAMES_TASK = "names"

# The taggers the agent runs, announced in the lease. The agent skips an id
# it does not know, so adding one here needs a matching agent build.
NAME_MODELS = ("wd-eva02-large-v3", "pixai-v0.9")

# Which pictures a backfill queues:
#   tagged   — pictures with a character tag you applied or confirmed: what
#              the guesses are measured against, and where the name mapping
#              is learned.
#   untagged — pictures with no character tag at all: where a guess helps.
NAME_SCOPES = ("tagged", "untagged")

# The guesses sure enough to suggest a name, by tagger, each with the floor
# it measured well at: WD EVA02 at 0.5 was right on 97% of the operator's
# tagged pictures it named; PixAI only at 0.85, where it was about as sure.
SURE_NAMERS = (("wd-eva02-large-v3", 0.5), ("pixai-v0.9", 0.85))


async def figures_for(session: AsyncSession, image_ids: list[int]) -> dict[int, list[dict]]:
    """Each picture's still-image figure regions as {region_id, bbox}, the
    boxes the agent crops for a per-figure guess."""
    if not image_ids:
        return {}
    rows = (
        await session.execute(
            select(
                ImageRegion.image_record_id, ImageRegion.id,
                ImageRegion.rx, ImageRegion.ry, ImageRegion.rw, ImageRegion.rh,
            )
            .where(
                ImageRegion.image_record_id.in_(image_ids),
                ImageRegion.kind == "figure",
                ImageRegion.frame_time.is_(None),
            )
            .order_by(ImageRegion.id)
        )
    ).all()
    out: dict[int, list[dict]] = {}
    for iid, rid, rx, ry, rw, rh in rows:
        out.setdefault(iid, []).append({"region_id": rid, "bbox": [rx, ry, rw, rh]})
    return out


def _clean(guess: dict[str, Any]) -> dict[str, Any] | None:
    """One submitted guess as column values, or None when it is malformed."""
    try:
        name = str(guess["name"]).strip()[:255]
        score = float(guess["score"])
        model = str(guess["model"])[:64]
    except (KeyError, TypeError, ValueError):
        return None
    category = guess.get("category")
    if not name or category not in NAME_CATEGORIES:
        return None
    bbox = guess.get("bbox")
    rx = ry = rw = rh = None
    if isinstance(bbox, list | tuple) and len(bbox) == 4:
        try:
            rx, ry, rw, rh = (float(v) for v in bbox)
        except (TypeError, ValueError):
            rx = ry = rw = rh = None
    region_id = guess.get("region_id")
    return {
        "model": model, "name": name, "category": category, "score": score,
        "region_id": int(region_id) if isinstance(region_id, int) else None,
        "rx": rx, "ry": ry, "rw": rw, "rh": rh,
    }


async def replace_guesses(
    session: AsyncSession, image_id: int, models: list[str], guesses: list[dict],
) -> int:
    """Replace the picture's guesses from each of `models` with `guesses`.

    A tagger's set for a picture is replaced whole, so running it again never
    piles up rows. A guess naming a figure region that is no longer on this
    picture (re-detected since the lease) keeps its box and drops the region
    id. Returns the number stored."""
    models = [str(m)[:64] for m in models]
    rows = [r for r in (_clean(g) for g in guesses) if r is not None]
    models = sorted(set(models) | {r["model"] for r in rows})
    if models:
        await session.execute(
            delete(NameGuess)
            .where(NameGuess.image_record_id == image_id)
            .where(NameGuess.model.in_(models))
        )
    wanted = {r["region_id"] for r in rows if r["region_id"] is not None}
    present = set(
        (
            await session.execute(
                select(ImageRegion.id).where(
                    ImageRegion.id.in_(wanted),
                    ImageRegion.image_record_id == image_id,
                )
            )
        ).scalars()
    ) if wanted else set()
    for r in rows:
        if r["region_id"] not in present:
            r["region_id"] = None
        session.add(NameGuess(image_record_id=image_id, **r))
    return len(rows)


def enqueue_statement(scope: str):
    """INSERT…SELECT queuing a 'names' job for every still picture in `scope`
    that has figure regions and has never had one. A finished or failed job
    blocks a second, as for the other GPU tasks; re-running a tagger is a
    reprocess."""
    if scope not in NAME_SCOPES:
        raise ValueError(f"unknown scope {scope!r}")
    has_figure = exists().where(
        ImageRegion.image_record_id == ImageRecord.id,
        ImageRegion.kind == "figure",
        ImageRegion.frame_time.is_(None),
    )
    already = exists().where(
        GpuJob.image_record_id == ImageRecord.id,
        GpuJob.task == NAMES_TASK,
    )
    char_tag = (
        select(image_tag.c.image_record_id)
        .join(Tag, Tag.id == image_tag.c.tag_id)
        .where(Tag.kind == TagKind.character)
    )
    if scope == "tagged":
        in_scope = ImageRecord.id.in_(char_tag.where(_positive_char_tag()))
    else:
        in_scope = ImageRecord.id.not_in(char_tag)
    sel = (
        select(ImageRecord.id, literal(NAMES_TASK), literal("pending"))
        .where(~func.coalesce(ImageRecord.mime, "").startswith("video/"))
        .where(has_figure)
        .where(~already)
        .where(in_scope)
    )
    return (
        insert(GpuJob)
        .from_select(["image_record_id", "task", "status"], sel)
        .returning(GpuJob.id)
    )


def sure_character_names(
    session: Session, image_ids: list[int], *, chunk: int = 5000,
) -> dict[int, set[str]]:
    """Each picture's character names a tagger is sure of, from the first
    tagger in SURE_NAMERS that names any (a picture or one of its figures).
    Sync, for the jobs that show names beside a group of pictures."""
    found: dict[int, dict[str, set[str]]] = {}
    floors = dict(SURE_NAMERS)
    for start in range(0, len(image_ids), chunk):
        for iid, model, name, score in session.execute(
            select(NameGuess.image_record_id, NameGuess.model, NameGuess.name, NameGuess.score)
            .where(
                NameGuess.image_record_id.in_(image_ids[start:start + chunk]),
                NameGuess.category == "character",
                NameGuess.model.in_(list(floors)),
            )
        ):
            if score >= floors[model]:
                found.setdefault(iid, {}).setdefault(model, set()).add(name)
    out: dict[int, set[str]] = {}
    for iid, by_model in found.items():
        for model, _floor in SURE_NAMERS:
            if by_model.get(model):
                out[iid] = by_model[model]
                break
    return out


def newest_guess_id(session: Session) -> int:
    """The id of the newest stored guess, 0 when there is none: it moves
    whenever a tagger has run on another picture."""
    return session.execute(select(func.max(NameGuess.id))).scalar() or 0
