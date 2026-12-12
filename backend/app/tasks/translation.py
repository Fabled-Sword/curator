"""Post-text translation Celery tasks.

Backfills non-English post title/description to the target language via the
self-hosted Interpreter LAN service, storing the result + engine_version so
viewing is instant and re-runs are cache-fast. Sync (Celery workers are sync),
same pattern as the other backfill sweeps. No-op unless translation is enabled,
a base URL is set, and the service is healthy.

Curator does NO language detection of its own: each field's translation is
accepted or rejected purely on Interpreter's reported engine + detected language
+ confidence (see ``interpreter_client.accepts_detection``) — a short English title Interpreter mis-labels as
a European language scores below the latin-script floor and is kept as-is.

Two entry points:
- ``translate_posts`` — the periodic untranslated sweep (every 8h;
  translated_source_lang IS NULL only), one bounded chunk per fire. The Settings
  "Translate now" button calls it with ``drain=True`` to chase the tail
  run-until-done and clear the whole backlog in a single press.
- ``retranslate_posts`` — after a model change, resets the stored translation
  columns for a scoped set of posts (all, or a given set of artists) so the
  untranslated selection re-runs them, then chases the tail until drained
  (run-until-done). The Interpreter cache keys on engine_version: a changed
  model genuinely re-translates, an unchanged one is ~1ms cache-fast.

And one for pictures:
- ``detect_picture_languages`` — asks Interpreter the language of the text
  read from each picture (services/ml/picture_text) and keeps what it reports.
  Hourly, and it carries on by itself until the backlog is done.
- ``read_pictures_with_interpreter`` — sends each still picture's file to
  Interpreter's /v1/ocr and keeps its reading beside the GPU agent's. Once a
  picture has it, the library takes the picture's text language from it
  (picture_text.reading_in_use). Hourly, and it carries on by itself until
  every picture is read.
"""
import io
import logging
import os
import time
from datetime import UTC, datetime

from celery.exceptions import SoftTimeLimitExceeded
from PIL import Image
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..celery_app import celery
from ..models import ImageRecord, ImportSettings, MLSettings, PictureText, Post
from ..services import interpreter_client as ic
from ..services import language_context as lc
from ..services import share_copy
from ..services.ml import picture_text as pt
from ..services.ml.picture_text import (
    PPOCR,
    readable_text,
    reading_in_use,
    unasked_statement,
)
from ..services.redis_client import single_flight
from ..utils.text import html_to_plain
from ._sync_engine import sync_session_factory as _sync_session_factory

log = logging.getLogger(__name__)

# Bound one run's work so it commits progress rather than dying at the time
# limit; the rest resumes next cycle (idempotent — only untranslated posts are
# picked, so an interrupted run just re-runs = rule-89 recovery).
_MAX_POSTS_PER_RUN = 300
# Short gap between run-until-done chunks so a big re-translate finishes on its
# own without monopolising the maintenance_long worker in one uninterrupted run.
_RETRANSLATE_COUNTDOWN = 5
# When Interpreter drains mid-chunk (graceful restart), resume the bulk
# re-translate after the service's Retry-After hint if it sent one, else this
# default; capped so a bogus/huge hint can't park the work longer than the daily
# beat's own safety net would.
_INTERRUPT_BACKOFF = 60
_INTERRUPT_BACKOFF_MAX = 900



def _interrupt_backoff(retry_after) -> int:
    """Seconds to wait before resuming after an Interpreter interruption: the
    server's Retry-After hint (capped), else the default."""
    if retry_after and retry_after > 0:
        return int(min(retry_after, _INTERRUPT_BACKOFF_MAX))
    return _INTERRUPT_BACKOFF


@celery.task(
    name="backend.app.tasks.translation.translate_posts",
    soft_time_limit=1800, time_limit=2100,
)
def translate_posts(drain: bool = False) -> str:
    """Translate untranslated non-English post title/description (default target
    en) via Interpreter. Per-post [title, description] batch → per-post detected
    language. Passthrough / already-target posts are marked handled (source ==
    target) with no stored translation. 503 or a connection error interrupts the
    run (retry next cycle); 400 stops it (fix config); posts done so far stay
    committed. No-op unless configured + healthy. Returns a summary string.

    ``drain`` (the Settings "Translate now" button) chases the tail
    run-until-done: on a clean chunk with work still remaining it re-enqueues
    itself until the untranslated backlog is zero, like ``retranslate_posts``. The
    periodic beat leaves it False → one bounded chunk per fire (the 8h cadence
    drives the rest, enough for the trickle of newly-imported posts)."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        ready = _translation_config(session)
        if isinstance(ready, str):
            return ready
        base_url, target, min_confidence = ready
        posts = _select_untranslated(session, None, _MAX_POSTS_PER_RUN)
        status, translated, retry_after = _translate_batch(
            session, posts, base_url, target, min_confidence,
        )
        # Drain mode (manual "Translate now"): chase the tail until the backlog is
        # zero, so one press clears the whole pile instead of one 300-chunk.
        # Termination is guaranteed — every handled post leaves the untranslated
        # set, so the remaining count strictly decreases each chunk.
        if status == "ok" and drain:
            remaining = _count_untranslated(session, None)
            if remaining:
                translate_posts.apply_async(
                    (), {"drain": True}, countdown=_RETRANSLATE_COUNTDOWN,
                )
                log.info(
                    "translate_posts: draining — %d remaining → re-enqueued",
                    remaining,
                )
        # Interpreter drained mid-chunk (graceful restart): don't make a manual
        # "Translate now" wait a whole beat cycle — re-enqueue after its
        # Retry-After hint (or the default backoff), preserving `drain` so a bulk
        # drain resumes cleanly. Self-terminating: once the service is down the
        # health gate returns "interpreter unavailable" early.
        elif status == "interrupted" and _count_untranslated(session, None):
            delay = _interrupt_backoff(retry_after)
            translate_posts.apply_async((), {"drain": drain}, countdown=delay)
            log.info(
                "translate_posts: interrupted (service draining) → retry in %ss",
                delay,
            )
    return _summary(status, translated, len(posts))


@celery.task(
    name="backend.app.tasks.translation.retranslate_posts",
    soft_time_limit=1800, time_limit=2100,
)
def retranslate_posts(artist_ids=None, _reset_done=False) -> str:
    """Re-translate posts after a model change. On the first call resets the
    stored translation columns to NULL for the scoped posts — all artists when
    ``artist_ids`` is falsy, else ``WHERE artist_id IN artist_ids`` — so the
    normal untranslated selection re-runs them through Interpreter. Then handles
    one bounded chunk and re-enqueues itself until the scoped backlog is drained
    (run-until-done; ``_reset_done`` guards against wiping fresh work on the
    follow-up chunks). No reset happens unless the service is configured +
    healthy, so translations are never cleared when they can't be rebuilt."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        ready = _translation_config(session)
        if isinstance(ready, str):
            return ready
        base_url, target, min_confidence = ready

        if not _reset_done:
            n = _reset_translations(session, artist_ids)
            log.info(
                "retranslate_posts: reset %d post(s) (artist_ids=%s)",
                n, artist_ids,
            )

        posts = _select_untranslated(session, artist_ids, _MAX_POSTS_PER_RUN)
        status, translated, retry_after = _translate_batch(
            session, posts, base_url, target, min_confidence,
        )

        # run-until-done: chase the tail when the chunk finished cleanly.
        # Termination is guaranteed: every handled post leaves the NULL set, so
        # the remaining count strictly decreases each chunk.
        if status == "ok":
            remaining = _count_untranslated(session, artist_ids)
            if remaining:
                retranslate_posts.apply_async(
                    (),
                    {"artist_ids": artist_ids, "_reset_done": True},
                    countdown=_RETRANSLATE_COUNTDOWN,
                )
                log.info(
                    "retranslate_posts: %d remaining → re-enqueued", remaining,
                )
        # Interpreter drained mid-chunk (graceful restart / 429 / 5xx): don't
        # stall the bulk re-translate until the daily beat — resume it after the
        # service's Retry-After hint (or the default backoff), with
        # _reset_done=True so the fresh work is never re-wiped. Self-terminating:
        # if the service is still down next run, _translation_config's health gate
        # returns "interpreter unavailable" early and nothing re-enqueues.
        elif status == "interrupted" and _count_untranslated(session, artist_ids):
            delay = _interrupt_backoff(retry_after)
            retranslate_posts.apply_async(
                (),
                {"artist_ids": artist_ids, "_reset_done": True},
                countdown=delay,
            )
            log.info(
                "retranslate_posts: interrupted (service draining) → retry in %ss",
                delay,
            )
    return _summary(status, translated, len(posts))


def _translation_config(session):
    """Resolve (base_url, target, min_confidence) if translation is enabled +
    healthy, else a short status string ("disabled" / "interpreter unavailable")
    for the caller to return. Centralises the guard so translate/retranslate agree
    exactly, including the operator-tunable acceptance floor."""
    cfg = ImportSettings.load_sync(session)
    if not cfg.translation_enabled or not cfg.interpreter_base_url.strip():
        return "disabled"
    base_url = cfg.interpreter_base_url.strip()
    target = (cfg.translation_target_lang or "en").strip() or "en"
    min_confidence = cfg.translation_min_confidence
    if not ic.health(base_url):
        return "interpreter unavailable"
    return base_url, target, min_confidence


def _untranslated_filter(stmt, artist_ids):
    """Add the untranslated-post predicate (+ optional artist scope) to a
    select/count over Post. Untranslated = translated_source_lang IS NULL with
    some text to translate."""
    stmt = stmt.where(
        Post.translated_source_lang.is_(None)
    ).where(or_(
        Post.post_title.is_not(None), Post.description.is_not(None),
    ))
    if artist_ids:
        stmt = stmt.where(Post.artist_id.in_(artist_ids))
    return stmt


def _select_untranslated(session, artist_ids, limit):
    return session.execute(
        _untranslated_filter(select(Post), artist_ids).limit(limit)
    ).scalars().all()


def _count_untranslated(session, artist_ids) -> int:
    return int(session.execute(
        _untranslated_filter(select(func.count(Post.id)), artist_ids)
    ).scalar_one())


def _reset_translations(session, artist_ids) -> int:
    """Clear the stored translation columns for scoped, already-handled posts so
    the untranslated sweep re-runs them. Only touches rows that were translated
    (translated_source_lang IS NOT NULL) — untranslated rows are already NULL.
    Skips 'keep original' posts (translation_override = 'original') so that choice
    survives a Re-translate-all. Returns the row count reset
    (commits it)."""
    stmt = (
        update(Post)
        .where(Post.translated_source_lang.is_not(None))
        .where(Post.translation_override != "original")
        .values(
            post_title_translated=None,
            description_translated=None,
            translated_source_lang=None,
            translation_engine_version=None,
            translated_at=None,
        )
    )
    if artist_ids:
        stmt = stmt.where(Post.artist_id.in_(artist_ids))
    n = session.execute(stmt).rowcount
    session.commit()
    return n


def _translate_batch(session, posts, base_url: str, target: str, min_confidence: float):
    """Translate each post in the chunk with a per-post commit (an interrupted
    run keeps progress). Returns (status, translated, retry_after) where status is
    one of "ok" / "interrupted" (unavailable/drain) / "stopped" (400) / "timeout";
    retry_after is the server's Retry-After hint in seconds on an interrupt, else
    None."""
    translated = 0
    for post in posts:
        try:
            translated += _translate_one(session, post, base_url, target, min_confidence)
            session.commit()
        except ic.InterpreterUnavailable as e:
            session.rollback()
            return "interrupted", translated, getattr(e, "retry_after", None)
        except ic.InterpreterBadRequest as e:
            session.rollback()
            log.warning("translate bad request: %s", e)
            return "stopped", translated, None
        except SoftTimeLimitExceeded:
            return "timeout", translated, None
    return "ok", translated, None


def _summary(status: str, translated: int, scanned: int) -> str:
    if status == "interrupted":
        return f"interrupted (service down) — translated={translated}"
    if status == "stopped":
        return f"stopped (bad request) — translated={translated}"
    if status == "timeout":
        return f"time limit — translated={translated}"
    return f"translated={translated} scanned={scanned}"


def _translate_field(
    text: str, base_url: str, target: str, min_confidence: float, force: bool = False,
):
    """Translate ONE field independently. Returns (translated, source_lang,
    engine_version), or (None, None, None) when there's nothing to store — empty
    text, already the target language, a passthrough (engine "none"), or a
    latin-script detection the acceptance gate rejects as too low-confidence (kept
    as the original). ``force`` (a per-post 'force' override) bypasses the
    confidence gate so a legitimately-foreign title Interpreter is only ~0.86 sure
    about is still stored; a genuine passthrough stores nothing regardless (there
    is no translation to force). Per-field (not aggregate first-item) detection so
    a non-English description still translates when the title is already English."""
    if not text:
        return None, None, None
    res = ic.translate([text], base_url=base_url, target=target)
    detected = res["detected_lang"] or target
    if detected == target or res["engine"] == "none":
        return None, None, None
    # Trust only Interpreter's own detection: keep the original
    # when a latin-script detection doesn't clear the confidence floor, so a short
    # English title mis-labelled as e.g. German isn't rewritten into the archive.
    # A 'force' override skips the gate — the operator is overriding a rejection.
    if not force and not ic.accepts_detection(
        detected, res.get("detected_confidence"), min_confidence,
    ):
        return None, None, None
    return res["translations"][0], detected, res["engine_version"]


def _store_translation(post, title_res, desc_res, target: str) -> int:
    """Apply per-field (translated, source_lang, engine_version) results to a post
    in place. Returns 1 if a translation was stored, 0 when the post is all
    passthrough/empty — in which case the translated columns are CLEARED and the
    post is marked handled (translated_source_lang = target). Clearing (not just
    leaving) matters on re-apply: a 'keep original' override, or a re-translate
    that now rejects a previously-accepted mis-flag, must remove the stale
    translation, not keep it."""
    title_tr, title_lang, title_ev = title_res
    desc_tr, desc_lang, desc_ev = desc_res
    if title_tr is None and desc_tr is None:
        post.post_title_translated = None
        post.description_translated = None
        post.translated_source_lang = target
        post.translation_engine_version = None
        post.translated_at = None
        return 0
    post.post_title_translated = title_tr
    post.description_translated = desc_tr
    # Source lang = whichever field was actually non-target (for a mixed post,
    # the translated field's language, not the already-English one).
    post.translated_source_lang = title_lang or desc_lang
    post.translation_engine_version = title_ev or desc_ev
    post.translated_at = datetime.now(UTC)
    return 1


def _translate_one(
    session, post, base_url: str, target: str, min_confidence: float,
) -> int:
    """Translate a post's title/description in place, each field independently,
    honoring the per-post override: 'original' keeps the original
    (clears any stored translation, no Interpreter call); 'force' translates even
    below the confidence floor; 'auto' (default) runs the acceptance gate. Returns
    1 if it stored a translation, else 0 (still marks the post handled so the sweep
    won't revisit it)."""
    if post.translation_override == "original":
        return _store_translation(post, (None, None, None), (None, None, None), target)
    force = post.translation_override == "force"
    title = (post.post_title or "").strip()
    desc = (html_to_plain(post.description) if post.description else "") or ""
    desc = desc.strip()
    title_res = _translate_field(title, base_url, target, min_confidence, force=force)
    desc_res = _translate_field(desc, base_url, target, min_confidence, force=force)
    return _store_translation(post, title_res, desc_res, target)


# --- Each picture's language ---------------------------------------------------
# One sweep at a time: the hourly beat and the sweep's own continuation would
# otherwise ask Interpreter about the same pictures twice. The lock lasts the
# hard time limit, so a killed worker frees it.
_LANGUAGE_LOCK = "fc:picture-language"
_LANGUAGE_TIME_LIMIT = 2100
# A run stops taking new pictures after this long and hands on to a fresh run,
# well inside the soft limit: a Japanese page is a full translation on
# Interpreter's LLM, several seconds each.
_LANGUAGE_BUDGET_SECONDS = 1500
_LANGUAGE_CHUNK = 50


@celery.task(
    name="backend.app.tasks.translation.detect_picture_languages",
    soft_time_limit=1800, time_limit=_LANGUAGE_TIME_LIMIT,
)
def detect_picture_languages() -> str:
    """Ask Interpreter the language of each picture's text and keep its answer
    (language, confidence, engine) on the picture's PP-OCRv5 reading. A
    picture with no readable line is marked checked without asking. Runs
    while reading the text in pictures and translation are both on and
    Interpreter is healthy; otherwise does nothing. Works until the backlog
    is done or its time budget is spent, then continues in a fresh run.
    Returns a summary string."""
    with single_flight(_LANGUAGE_LOCK, _LANGUAGE_TIME_LIMIT, "picture languages") as took:
        if not took:
            return "busy"
        status, asked, retry_after, remaining = _language_sweep()
    # After the lock is released, so the continuation can take it.
    if status == "budget" and remaining:
        detect_picture_languages.apply_async((), countdown=_RETRANSLATE_COUNTDOWN)
    elif status == "interrupted" and remaining:
        detect_picture_languages.apply_async((), countdown=_interrupt_backoff(retry_after))
    return f"{status} — asked={asked} remaining={remaining}"


def _language_sweep() -> tuple[str, int, float | None, int]:
    """The sweep under the lock: (status, pictures asked, Retry-After hint,
    pictures still waiting). status is "ok" (none left), "budget" (time to
    hand on), "interrupted" (Interpreter busy or down), "stopped" (it refused
    the request), "timeout", or why nothing ran ("disabled" and the like)."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        if not MLSettings.load_sync(session).text_reading_enabled:
            return "text reading off", 0, None, 0
        ready = _translation_config(session)
        if isinstance(ready, str):
            return ready, 0, None, 0
        base_url, target, min_confidence = ready
        started = time.monotonic()
        asked = 0
        # Interpreter's /v1/detect names a chunk's languages in one call
        # without translating; an Interpreter older than it is asked through
        # translate, one picture at a time.
        use_detect = True
        # What Interpreter says of itself; from 1.2.0 it takes the language
        # context (services/language_context), built once a run needs it.
        about: dict = {}
        context: _LanguageContext | None = None
        while True:
            found_rows = session.execute(_unasked_by_source(_LANGUAGE_CHUNK)).all()
            if not found_rows:
                return "ok", asked, None, 0
            rows = [r[0] for r in found_rows]
            if use_detect:
                if time.monotonic() - started > _LANGUAGE_BUDGET_SECONDS:
                    return "budget", asked, None, _count_language_waiting(session)
                try:
                    if context is None and lc.version_at_least(
                        about.get("version"), _CONTEXT_FROM_VERSION,
                    ):
                        context = _language_context(session, min_confidence)
                    if context is None:
                        asked += _detect_languages(rows, base_url, about=about)
                    else:
                        for group, cands, hints in context.groups(found_rows):
                            asked += _detect_languages(
                                group, base_url, candidates=cands, hints=hints, about=about,
                            )
                    session.commit()
                    continue
                except ic.DetectUnsupported:
                    session.rollback()
                    use_detect = False
                    log.info("picture language: Interpreter has no /v1/detect; "
                             "asking through translate")
                    continue
                except ic.InterpreterUnavailable as e:
                    session.rollback()
                    return ("interrupted", asked, getattr(e, "retry_after", None),
                            _count_language_waiting(session))
                except ic.InterpreterBadRequest as e:
                    session.rollback()
                    log.warning("picture language: bad request: %s", e)
                    return "stopped", asked, None, _count_language_waiting(session)
                except SoftTimeLimitExceeded:
                    session.rollback()
                    return "timeout", asked, None, _count_language_waiting(session)
            for row in rows:
                if time.monotonic() - started > _LANGUAGE_BUDGET_SECONDS:
                    return "budget", asked, None, _count_language_waiting(session)
                try:
                    asked += _ask_language(row, base_url, target)
                    session.commit()
                except ic.InterpreterUnavailable as e:
                    session.rollback()
                    return ("interrupted", asked, getattr(e, "retry_after", None),
                            _count_language_waiting(session))
                except ic.InterpreterBadRequest as e:
                    session.rollback()
                    log.warning("picture language: bad request: %s", e)
                    return "stopped", asked, None, _count_language_waiting(session)
                except SoftTimeLimitExceeded:
                    session.rollback()
                    return "timeout", asked, None, _count_language_waiting(session)


def _detect_languages(
    rows: list[PictureText], base_url: str, *,
    candidates: list[str] | None = None, hints: dict[str, float] | None = None,
    about: dict | None = None,
) -> int:
    """Record Interpreter's language for a chunk of readings, in place, from
    one /v1/detect call: language, confidence and the letters it rests on.
    `candidates` and `hints` are the language context for every reading in
    the call. A reading with no line worth asking about is checked with no
    language. Returns how many readings were asked about."""
    words = [readable_text(row.lines or []) for row in rows]
    asking = [i for i, w in enumerate(words) if w]
    found = ic.detect(
        [words[i] for i in asking], base_url=base_url,
        candidates=candidates, hints=hints, about=about,
    ) if asking else []
    now = datetime.now(UTC)
    for i, d in zip(asking, found, strict=True):
        row = rows[i]
        row.language = _clip(d["language"], 16)
        row.language_confidence = d["confidence"]
        row.language_chars = d["chars"]
        row.language_engine = "detect"
    for row in rows:
        row.language_checked_at = now
    return len(asking)


def _ask_language(row: PictureText, base_url: str, target: str) -> int:
    """Record Interpreter's language for one reading through translate, in
    place, for an Interpreter without /v1/detect. Returns 1 when Interpreter
    was asked, 0 when the reading had no line worth asking about (checked,
    with no language). source "auto" is what makes Interpreter detect; with a
    source named it would stamp that language at 1.0."""
    words = readable_text(row.lines or [])
    if words:
        res = ic.translate([words], base_url=base_url, target=target, source="auto")
        row.language = _clip(res["detected_lang"], 16)
        row.language_confidence = res["detected_confidence"]
        row.language_chars = None
        row.language_engine = _clip(res["engine"], 32)
    row.language_checked_at = datetime.now(UTC)
    return 1 if words else 0


# The first Interpreter version that takes candidates and hints. An older one
# ignores them, but its answers would be read as if they had been used.
_CONTEXT_FROM_VERSION = (1, 2, 0)


def _unasked_by_source(limit: int):
    """unasked_statement's readings with each one's artist and post, grouped
    by artist and post so a chunk shares as much language context as it can."""
    return (
        select(PictureText, ImageRecord.artist_id, ImageRecord.primary_post_id)
        .join(ImageRecord, ImageRecord.id == PictureText.image_record_id)
        .where(
            PictureText.reader == PPOCR, reading_in_use(),
            PictureText.language_checked_at.is_(None),
        )
        .order_by(ImageRecord.artist_id, ImageRecord.primary_post_id, PictureText.id)
        .limit(limit)
    )


class _LanguageContext:
    """The library's language context for one sweep run: its candidates, each
    artist's hints, and each post's title tag."""

    def __init__(self, cands, by_artist, declared):
        self.cands = cands
        self.by_artist = by_artist
        self.declared = declared

    def groups(self, found_rows):
        """(readings, candidates, hints) for each artist and title tag in a
        chunk of (reading, artist id, post id) rows, in chunk order."""
        out: dict[tuple, list[PictureText]] = {}
        for row, artist_id, post_id in found_rows:
            out.setdefault((artist_id, self.declared.get(post_id)), []).append(row)
        for (artist_id, declared), rows in out.items():
            hints = lc.post_hints(declared, self.by_artist.get(artist_id), self.cands)
            yield rows, self.cands, hints


def _language_context(session, min_confidence: float) -> _LanguageContext:
    """Build the run's language context from what the library already holds:
    post title tags, and Interpreter's trusted answers for read pictures."""
    cfg = ImportSettings.load_sync(session)
    declared = {}
    for post_id, title in session.execute(
        select(Post.id, Post.post_title).where(Post.post_title.is_not(None))
    ).all():
        lang = lc.declared_language(title)
        if lang:
            declared[post_id] = lang
    known: list[str] = []
    per_artist: dict[int, dict[str, int]] = {}
    for artist_id, post_id, lang, conf, chars in session.execute(
        select(
            ImageRecord.artist_id, ImageRecord.primary_post_id, PictureText.language,
            PictureText.language_confidence, PictureText.language_chars,
        )
        .join(ImageRecord, ImageRecord.id == PictureText.image_record_id)
        .where(reading_in_use(), PictureText.language.is_not(None))
    ).all():
        page = lc.page_language(
            declared.get(post_id), ic.trusted_language(lang, conf, min_confidence, chars),
        )
        if not page:
            continue
        known.append(page)
        if artist_id is not None:
            counts = per_artist.setdefault(artist_id, {})
            counts[page] = counts.get(page, 0) + 1
    always = ["en", *(ic.primary_language(c) for c in cfg.preferred_languages or [])]
    cands = lc.candidates(known, always)
    by_artist = {
        a: hints for a, counts in per_artist.items()
        if cands and (hints := lc.artist_hints(counts, cands))
    }
    return _LanguageContext(cands, by_artist, declared)


def _clip(value, size: int) -> str | None:
    """A reported value cut to its column's size, or None when it is empty."""
    return str(value)[:size] if value else None


def _count_language_waiting(session) -> int:
    return int(session.execute(
        select(func.count()).select_from(unasked_statement(None).subquery())
    ).scalar_one())


# --- Reading pictures with Interpreter -------------------------------------------
# One sweep at a time, for the same reason as the language sweep: two would
# send the same pictures. Interpreter reads one request at a time, so a second
# sweep would only queue behind the first on its side too.
_READ_LOCK = "fc:picture-read-interpreter"
_READ_TIME_LIMIT = 2100
# A run stops taking new pictures after this long and hands on to a fresh run,
# well inside the soft limit, so other long maintenance work gets the lane
# between runs. A page takes 1-7 s on Interpreter's CPU.
_READ_BUDGET_SECONDS = 1500
_READ_CHUNK = 25
# The longest one picture's read may take. A long strip or a large page takes
# seconds; a read still going after this long is recorded as not read rather
# than holding up the library.
_READ_TIMEOUT = 300
# The largest file the service accepts (it answers 413 above 20 MB). A larger
# picture is sent as a copy re-encoded under this, so it is read rather than
# refused; reading a page at a smaller size finds the same text.
_READ_MAX_BYTES = 20_000_000


@celery.task(
    name="backend.app.tasks.translation.read_pictures_with_interpreter",
    soft_time_limit=1800, time_limit=_READ_TIME_LIMIT,
)
def read_pictures_with_interpreter() -> str:
    """Read the text in each still picture with Interpreter's /v1/ocr and
    keep it as the picture's 'interpreter' reading, beside the GPU agent's.
    Each picture is read once; one Interpreter refuses is kept with the reason
    and not sent again. Runs while the switch is on and Interpreter's address
    is set; otherwise does nothing. Works until every picture is read or its
    time budget is spent, then continues in a fresh run; when Interpreter is
    busy or down it waits as long as Interpreter asks. Returns a summary."""
    with single_flight(_READ_LOCK, _READ_TIME_LIMIT, "picture reading") as took:
        if not took:
            return "busy"
        status, read, retry_after, remaining = _read_sweep()
    # After the lock is released, so the continuation can take it.
    if status == "budget" and remaining:
        read_pictures_with_interpreter.apply_async((), countdown=_RETRANSLATE_COUNTDOWN)
    elif status == "interrupted" and remaining:
        read_pictures_with_interpreter.apply_async((), countdown=_interrupt_backoff(retry_after))
    return f"{status} — read={read} remaining={remaining}"


def _read_sweep() -> tuple[str, int, float | None, int]:
    """The sweep under the lock: (status, pictures read, Retry-After hint,
    pictures still waiting). status is "ok" (none left), "budget" (time to
    hand on), "interrupted" (Interpreter busy or down), "off" (the switch was
    turned off), "timeout", or why nothing ran."""
    SessionLocal = _sync_session_factory()
    with SessionLocal() as session:
        if not _interpreter_reading_on(session):
            return "off", 0, None, 0
        cfg = ImportSettings.load_sync(session)
        base_url = cfg.interpreter_base_url.strip()
        if not base_url:
            return "no translation service address", 0, None, 0
        context = _language_context(session, cfg.translation_min_confidence)
        started = time.monotonic()
        read = 0
        while True:
            found_rows = session.execute(pt.unread_by_interpreter_statement(_READ_CHUNK)).all()
            if not found_rows:
                return "ok", read, None, 0
            for group, cands, hints in context.groups(found_rows):
                for image in group:
                    if time.monotonic() - started > _READ_BUDGET_SECONDS:
                        return "budget", read, None, _count_unread(session)
                    try:
                        _read_picture(session, image, base_url, cands, hints)
                        session.commit()
                        read += 1
                    except ic.InterpreterUnavailable as e:
                        session.rollback()
                        return ("interrupted", read, getattr(e, "retry_after", None),
                                _count_unread(session))
                    except SoftTimeLimitExceeded:
                        session.rollback()
                        return "timeout", read, None, _count_unread(session)
            # Turning the switch off stops the sweep at the next chunk.
            if not _interpreter_reading_on(session):
                return "off", read, None, _count_unread(session)


def _read_picture(session, image: ImageRecord, base_url: str, cands, hints) -> None:
    """Read one picture with Interpreter and store its reading, or why it was
    not read: the file is gone, or Interpreter refused it."""
    try:
        with open(image.path, "rb") as f:
            data = f.read()
    except OSError as e:
        values = pt.refused_row(f"file not readable: {e.strerror or e}")
    else:
        fitted = _fit_for_reading(
            data, os.path.basename(image.path), image.width, image.height,
        )
        if fitted is None:
            values = pt.refused_row(
                f"over the service's {_READ_MAX_BYTES // 1_000_000} MB limit, "
                "and no smaller copy could be made"
            )
        else:
            body, name, width, height = fitted
            try:
                answer = ic.ocr(
                    body, filename=name, base_url=base_url,
                    timeout=_READ_TIMEOUT, candidates=cands, hints=hints,
                )
                # The service's boxes are in the pixels of the file it read.
                values = pt.interpreter_row(answer, width, height)
            except ic.PictureRefused as e:
                values = pt.refused_row(str(e))
    session.execute(
        pg_insert(PictureText)
        .values(image_record_id=image.id, reader=pt.INTERPRETER, **values)
        .on_conflict_do_update(constraint="uq_picture_text_image_reader", set_=values)
    )


def _fit_for_reading(data: bytes, name: str, width, height):
    """(file, file name, width, height) to send for one picture: the file as
    it is while it is within the service's limit, otherwise a copy re-encoded
    under it, named and measured as the copy. An animation's copy is its first
    frame, which is the frame the service reads. None when the picture can't
    be opened to make a copy."""
    if len(data) <= _READ_MAX_BYTES:
        return data, name, width, height
    copy = share_copy.render_share_copy(data, _READ_MAX_BYTES)
    if copy is None:
        # Animated (render_share_copy keeps those whole) or unreadable.
        frame = _first_frame(data)
        copy = share_copy.render_share_copy(frame, _READ_MAX_BYTES) if frame else None
    if copy is None or len(copy.data) > _READ_MAX_BYTES:
        return None
    with Image.open(io.BytesIO(copy.data)) as im:
        size = im.size
    return copy.data, os.path.splitext(name)[0] + copy.ext, size[0], size[1]


def _first_frame(data: bytes) -> bytes | None:
    """An animation's first frame as a PNG, or None when it can't be opened."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.seek(0)
            frame = im.convert("RGBA" if "transparency" in im.info else "RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    buf = io.BytesIO()
    frame.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def _interpreter_reading_on(session) -> bool:
    """The switch as stored now, read afresh rather than from the session."""
    return bool(session.execute(
        select(MLSettings.text_reading_interpreter_enabled).where(MLSettings.id == 1)
    ).scalar_one())


def _count_unread(session) -> int:
    return int(session.execute(pt.unread_by_interpreter_count()).scalar_one())
