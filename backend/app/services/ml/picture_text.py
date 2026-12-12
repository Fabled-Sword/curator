"""The text in pictures: the GPU agent's 'text' task reads the words in a
still picture with PP-OCRv5 and Curator stores them in `picture_text`.

Reading is opt-in (ml_settings.text_reading_enabled): while it is off no text
job is queued, so the agent never downloads the text reader's models. Turning
it on queues every still picture once; the hourly sweep then queues new ones.
A finished or failed job blocks a second, as for the other GPU tasks.

Curator decides no language itself (rule: Interpreter detects, Curator
consumes). The language sweep in tasks/translation.py sends each picture's
readable lines to the translation service and keeps the language and
confidence it reports on the reader's row.

A reader better at one language re-reads a picture only once that service has
named its language: the 'text_ja' task re-reads each line PP-OCRv5 found in a
Japanese picture with manga-ocr, which reads Japanese comic lettering more
truly (ユバァ where PP-OCRv5 read ュバ). manga-ocr has no detector of its own,
so it reads PP-OCRv5's boxes and finds no line PP-OCRv5 missed. Its text is a
second row, reader 'manga-ocr', beside PP-OCRv5's. It is a separate opt-in
(ml_settings.text_reading_japanese_enabled) because its model is a separate
download.

The translation service can read pictures too, on its own CPU with no GPU
memory (ml_settings.text_reading_interpreter_enabled, its own switch and
independent of the agent's). Its reading is a row of its own, reader
'interpreter', with the page's language as the service named it from the
image. It sits beside the agent's rows, read by the words search like every
reader, while the language, the Japanese re-read and translation go on using
PP-OCRv5's row.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, delete, exists, func, insert, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ...models import GpuJob, ImageRecord, PictureText
from .. import interpreter_client as ic

TEXT_TASK = "text"
TEXT_JA_TASK = "text_ja"

# The key each reader stores its row under. PP-OCRv5 reads every language
# it knows (Chinese, Japanese, English and other Latin-script text) with one
# model, so it is the first reader for every picture.
PPOCR = "ppocr"
# manga-ocr, for Japanese pages: it re-reads PP-OCRv5's lines (TEXT_JA_TASK).
MANGA_OCR = "manga-ocr"
# The readers the GPU agent may submit for.
READERS = (PPOCR, MANGA_OCR)
# The translation service's /v1/ocr, which reads every picture whole
# (tasks/translation.read_pictures_with_interpreter). Curator stores its rows
# itself, so it is not one the agent may submit for.
INTERPRETER = "interpreter"
# The reader each text task's agent reports.
READER_OF_TASK = {TEXT_TASK: PPOCR, TEXT_JA_TASK: MANGA_OCR}
# The language a reader is for, as the translation service names it.
JAPANESE = "ja"

# Bounds on what one submit may store. A comic page holds tens of lines; these
# are far above that, and only stop a malformed submit from filling a row.
MAX_LINES = 2000
MAX_LINE_CHARS = 2000

# Which lines go to Interpreter: those the reader is sure of, with at least
# two letters. Page numbers, stray marks and one-letter sound effects
# otherwise outweigh a page's few lines of dialogue. The filter judges how a
# line was read, not its language: str.isalpha counts letters in any script.
# On the bench pages it raised the English pages Interpreter named rightly
# from 3 of 10 to 5 of 10, and left the Japanese pages right.
MIN_LINE_SCORE = 0.8
MIN_LINE_LETTERS = 2
# Interpreter is sent at most this much of a page. A page's language shows in
# its first lines, and a long page would otherwise be a long translation.
MAX_LANGUAGE_CHARS = 2000

# What a re-read sets on the row: the new text has not been asked about yet.
_LANGUAGE_UNASKED = {
    "language": None, "language_confidence": None, "language_chars": None,
    "language_engine": None, "language_checked_at": None,
}


def _clean_line(line: Any) -> dict | None:
    """One submitted line as stored, or None when it is malformed or empty. A
    line without a score is kept with score None: manga-ocr reports none."""
    if not isinstance(line, dict):
        return None
    words = str(line.get("text") or "").strip()[:MAX_LINE_CHARS]
    if not words:
        return None
    try:
        score = None if line.get("score") is None else round(float(line["score"]), 4)
    except (TypeError, ValueError):
        return None
    box = line.get("box")
    try:
        points = [[round(float(x), 5), round(float(y), 5)] for x, y in box]
    except (TypeError, ValueError):
        return None
    if len(points) != 4:
        return None
    return {"text": words, "score": score, "box": points}


async def store_text(
    session: AsyncSession, image_id: int, reader: str, model: str,
    lines: list, seconds: float | None,
) -> int:
    """Store what `reader` read in the picture, replacing its earlier row.
    Malformed lines are left out. Returns the number of lines stored.

    A new PP-OCRv5 reading takes back the picture's finished or waiting
    'text_ja' job: its boxes may have changed, and the language is asked
    again, so the Japanese sweep queues the picture afresh if it is still
    Japanese. A job the agent holds finishes."""
    rows = [r for r in (_clean_line(x) for x in lines[:MAX_LINES]) if r is not None]
    try:
        spent = round(float(seconds), 3) if seconds is not None else None
    except (TypeError, ValueError):
        spent = None
    values = {
        "model": str(model)[:128],
        "lines": rows,
        "text": "\n".join(r["text"] for r in rows),
        "seconds": spent,
        "read_at": datetime.now(UTC),
        **_LANGUAGE_UNASKED,
    }
    await session.execute(
        pg_insert(PictureText)
        .values(image_record_id=image_id, reader=reader, **values)
        .on_conflict_do_update(constraint="uq_picture_text_image_reader", set_=values)
    )
    if reader == PPOCR:
        await session.execute(
            delete(GpuJob).where(
                GpuJob.image_record_id == image_id,
                GpuJob.task == TEXT_JA_TASK,
                GpuJob.status != "leased",
            )
        )
    return len(rows)


def interpreter_lines(regions: Any, width: int | None, height: int | None) -> list:
    """The translation service's regions as stored lines: its text, its
    confidence as the score, and its [x, y, w, h] pixel box as four corners in
    fractions of the picture, like every reader's. A region is a whole text
    block (a bubble or a paragraph), not a single line. Malformed regions are
    left out; with no known size there are no boxes to place, so nothing is
    kept."""
    if not isinstance(regions, list) or not width or not height:
        return []
    out = []
    for region in regions:
        if not isinstance(region, dict):
            continue
        try:
            x, y, w, h = (float(v) for v in region.get("bbox") or ())
        except (TypeError, ValueError):
            continue
        left, top = max(0.0, x / width), max(0.0, y / height)
        right, bottom = min(1.0, (x + w) / width), min(1.0, (y + h) / height)
        line = _clean_line({
            "text": region.get("text"),
            "score": region.get("confidence"),
            "box": [[left, top], [right, top], [right, bottom], [left, bottom]],
        })
        if line is not None:
            out.append(line)
    return out[:MAX_LINES]


def interpreter_row(answer: dict, width: int | None, height: int | None) -> dict:
    """The picture_text values for one /v1/ocr answer: the lines, the joined
    text, which reader and service versions read it, the seconds it spent,
    and the page's language exactly as the service named it. A picture the
    service found no text in is stored with no lines and no language."""
    ocr = answer.get("ocr") if isinstance(answer.get("ocr"), dict) else {}
    about = answer.get("interpreter") if isinstance(answer.get("interpreter"), dict) else {}
    lines = interpreter_lines(answer.get("regions"), width, height)
    page = answer.get("language") if isinstance(answer.get("language"), dict) else {}
    language = str(page.get("language") or "")[:16]
    found = bool(lines) and language not in ("", "und")
    try:
        seconds = round(float(ocr["duration_ms"]) / 1000, 3)
    except (KeyError, TypeError, ValueError):
        seconds = None
    model = " · ".join(
        part for part in (
            str(ocr.get("engine_version") or ""),
            f"Interpreter {about['version']}" if about.get("version") else "",
        ) if part
    ) or "unknown"
    return {
        "model": model[:128],
        "lines": lines,
        "text": "\n".join(line["text"] for line in lines),
        "seconds": seconds,
        "read_at": datetime.now(UTC),
        "error": None,
        "language": language if found else None,
        "language_confidence": ic.confidence_value(page.get("confidence")) if found else None,
        "language_chars": ic.letter_count(page.get("chars")) if found else None,
        "language_engine": "ocr" if found else None,
        "language_checked_at": datetime.now(UTC),
    }


def refused_row(reason: str) -> dict:
    """The picture_text values for a picture the service would not read: no
    text, and why, so the picture is not sent again."""
    return {
        "model": "not read", "lines": [], "text": "", "seconds": None,
        "read_at": datetime.now(UTC), "error": str(reason)[:500],
        **_LANGUAGE_UNASKED, "language_checked_at": datetime.now(UTC),
    }


def reading_in_use():
    """The condition on a picture_text row that it is the reading the library
    uses for the picture's text and language: the translation service's, once
    it has read the picture, and the GPU agent's PP-OCRv5 reading until then.
    The service reads each whole picture and names its language from the
    image, which the agent's reading plus a language guess from its text does
    less reliably. A picture the service could not read keeps the agent's."""
    other = aliased(PictureText)
    read_by_service = exists().where(
        other.image_record_id == PictureText.image_record_id,
        other.reader == INTERPRETER,
        other.error.is_(None),
    ).correlate(PictureText)
    return or_(
        and_(PictureText.reader == INTERPRETER, PictureText.error.is_(None)),
        and_(PictureText.reader == PPOCR, ~read_by_service),
    )


def unread_by_interpreter_statement(limit: int):
    """Still pictures the translation service has not read, with each one's
    artist and post so a chunk can share its language context: (picture,
    artist id, post id), oldest first, at most `limit`. A video is left out,
    as for the agent: its frames are a sample, not pages."""
    already = exists().where(
        PictureText.image_record_id == ImageRecord.id,
        PictureText.reader == INTERPRETER,
    )
    return (
        select(ImageRecord, ImageRecord.artist_id, ImageRecord.primary_post_id)
        .where(~func.coalesce(ImageRecord.mime, "").startswith("video/"))
        .where(~already)
        .order_by(ImageRecord.id)
        .limit(limit)
    )


def unread_by_interpreter_count():
    """How many still pictures the translation service has not read."""
    return select(func.count()).select_from(
        unread_by_interpreter_statement(None).with_only_columns(ImageRecord.id).subquery()
    )


def readable_text(lines: list) -> str:
    """The lines of a stored reading that are sent to Interpreter, joined by
    newlines and cut to MAX_LANGUAGE_CHARS; empty when no line qualifies."""
    kept = [
        line["text"] for line in lines
        if line.get("score", 0) >= MIN_LINE_SCORE
        and sum(ch.isalpha() for ch in line.get("text", "")) >= MIN_LINE_LETTERS
    ]
    return "\n".join(kept)[:MAX_LANGUAGE_CHARS]


def unasked_statement(limit: int | None):
    """The PP-OCRv5 readings Interpreter has not been asked about, oldest
    first, at most `limit` of them (None for all). Only PP-OCRv5's reading is asked: it reads every picture, and a
    reader for one language runs only after this answer. A picture the
    translation service has read is not asked about: its reading named the
    language already."""
    return (
        select(PictureText)
        .where(
            PictureText.reader == PPOCR, reading_in_use(),
            PictureText.language_checked_at.is_(None),
        )
        .order_by(PictureText.id)
        .limit(limit)
    )


def enqueue_statement():
    """INSERT…SELECT queuing a 'text' job for every still picture that has
    never had one. A video is left out: its frames are a sample, not pages."""
    already = exists().where(
        GpuJob.image_record_id == ImageRecord.id,
        GpuJob.task == TEXT_TASK,
    )
    sel = (
        select(ImageRecord.id, literal(TEXT_TASK), literal("pending"))
        .where(~func.coalesce(ImageRecord.mime, "").startswith("video/"))
        .where(~already)
    )
    return (
        insert(GpuJob)
        .from_select(["image_record_id", "task", "status"], sel)
        .returning(GpuJob.id)
    )


def unqueue_statement():
    """DELETE of the text jobs still waiting, for when reading is turned off.
    A job the agent holds finishes; its picture keeps what was read."""
    return delete(GpuJob).where(GpuJob.task == TEXT_TASK, GpuJob.status == "pending")


def japanese_candidates_statement():
    """The PP-OCRv5 readings the translation service named Japanese whose
    picture has never had a 'text_ja' job: (image id, language, confidence).
    The primary subtag narrows the scan; `trusted_japanese` decides. A picture
    the translation service has read is left out: it reads Japanese pages with
    manga-ocr itself."""
    already = exists().where(
        GpuJob.image_record_id == PictureText.image_record_id,
        GpuJob.task == TEXT_JA_TASK,
    )
    return (
        select(
            PictureText.image_record_id, PictureText.language,
            PictureText.language_confidence,
        )
        .where(
            PictureText.reader == PPOCR,
            reading_in_use(),
            PictureText.text != "",
            func.lower(func.split_part(PictureText.language, "-", 1)) == JAPANESE,
            ~already,
        )
        .order_by(PictureText.image_record_id)
    )


def trusted_japanese(language: str | None, confidence, min_confidence: float) -> bool:
    """Is this the translation service's Japanese, sure enough to act on? The
    same trust as translation (interpreter_client.trusted_language)."""
    return ic.trusted_language(language, confidence, min_confidence) == JAPANESE


def unqueue_japanese_statement():
    """DELETE of the 'text_ja' jobs still waiting, for when Japanese re-reading
    is turned off (or reading altogether)."""
    return delete(GpuJob).where(GpuJob.task == TEXT_JA_TASK, GpuJob.status == "pending")


async def boxes_for(session: AsyncSession, image_ids: list[int]) -> dict[int, list]:
    """Each picture's PP-OCRv5 line boxes, in reading order, for a 'text_ja'
    lease: manga-ocr reads the same lines."""
    if not image_ids:
        return {}
    rows = await session.execute(
        select(PictureText.image_record_id, PictureText.lines)
        .where(PictureText.reader == PPOCR, PictureText.image_record_id.in_(image_ids))
    )
    return {
        image_id: [line["box"] for line in (lines or []) if line.get("box")]
        for image_id, lines in rows
    }


async def text_progress(session: AsyncSession) -> dict:
    """The text jobs by status, and how many pictures have text stored."""
    counts = dict(
        (
            await session.execute(
                select(GpuJob.status, func.count())
                .where(GpuJob.task == TEXT_TASK)
                .group_by(GpuJob.status)
            )
        ).all()
    )
    japanese = dict(
        (
            await session.execute(
                select(GpuJob.status, func.count())
                .where(GpuJob.task == TEXT_JA_TASK)
                .group_by(GpuJob.status)
            )
        ).all()
    )
    read, with_words = (
        await session.execute(
            select(func.count(), func.count().filter(PictureText.text != ""))
            .where(PictureText.reader == PPOCR)
        )
    ).one()
    language_waiting = (
        await session.execute(
            select(func.count()).select_from(unasked_statement(None).subquery())
        )
    ).scalar_one()
    # The pages' languages as the library uses them (reading_in_use).
    languages = (
        await session.execute(
            select(PictureText.language, func.count())
            .where(reading_in_use(), PictureText.language.is_not(None))
            .group_by(PictureText.language)
            .order_by(func.count().desc(), PictureText.language)
        )
    ).all()
    interp_read, interp_words, interp_failed = (
        await session.execute(
            select(
                func.count().filter(PictureText.error.is_(None)),
                func.count().filter(PictureText.error.is_(None), PictureText.text != ""),
                func.count().filter(PictureText.error.is_not(None)),
            )
            .where(PictureText.reader == INTERPRETER)
        )
    ).one()
    interp_waiting = (await session.execute(unread_by_interpreter_count())).scalar_one()
    return {
        "pending": counts.get("pending", 0),
        "leased": counts.get("leased", 0),
        "done": counts.get("done", 0),
        "error": counts.get("error", 0),
        "read": read,
        "with_words": with_words,
        # Interpreter's languages, most pictures first. The confidence is not
        # applied here: these are what it answered.
        "languages": [{"language": lang, "pictures": n} for lang, n in languages],
        "language_waiting": language_waiting,
        # Japanese pages re-read by manga-ocr: its jobs by status.
        "japanese": {
            "pending": japanese.get("pending", 0) + japanese.get("leased", 0),
            "done": japanese.get("done", 0),
            "error": japanese.get("error", 0),
        },
        # Pictures the translation service has read on its own CPU, beside
        # the agent: read (with words among them), not read with a reason,
        # and still waiting.
        "interpreter_reader": {
            "read": interp_read,
            "with_words": interp_words,
            "failed": interp_failed,
            "waiting": interp_waiting,
        },
    }
