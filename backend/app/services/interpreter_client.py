"""Translation client — a thin SYNC wrapper over a self-hosted translation
service that speaks the LibreTranslate API, on your network. Two kinds work:

- LibreTranslate itself (or anything serving its API): POST `/translate`,
  GET `/health`. Its detection confidence is a percentage (0-100).
- A service serving the same API under `/v1` (`/v1/translate`, and a
  `/v1/health` that reports `{engines: {llm: bool}}`), which may add an
  `interpreter: {engine, engine_version}` block to each answer. The client
  tries `/v1` first and falls back to the plain paths when the service
  answers 404 there.

Sync (requests) because the only caller is the sync celery translate sweep, and
it mirrors FC's other platform clients. The service knows nothing about Curator —
all Curator logic stays here. base_url is operator-configured (empty until set;
behind a reverse proxy).

The contract: POST `{q, source, target, engine}` answers `{translatedText,
detectedLanguage: {language, confidence}}` (and optionally `interpreter`), the
translations in the order sent. One text goes as a string, several as a list.
`engine` is ignored by a service that doesn't know it, and no API key is sent,
so a LibreTranslate instance must run without one. 429 and 5xx mean "try
later" (with Retry-After when the service sends it), and 400 means the request
itself is wrong.
"""
from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..utils.retry_after import parse_retry_after


class InterpreterUnavailable(Exception):
    """The translation engine is down / unreachable / draining — a connection
    error, HTTP 429, or a 5xx (commonly 502/503/504 through a reverse proxy while
    the service restarts). Retry later, don't drop the item. ``retry_after`` holds
    the server's Retry-After hint in seconds when it sent one, so the caller can
    back off exactly as long as it's asked to."""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class InterpreterBadRequest(Exception):
    """Bad request params (HTTP 400)."""


# --- Trusting a detection ------------------------------------------------------
# Curator does no language detection of its own: it trusts or distrusts
# Interpreter's reported detection, nothing more. CJK is script-detected
# (kana/hangul/kanji) and reliably right, so ja/ko/zh are trusted outright
# (pure-kanji Japanese can come back labelled zh ~0.75, still CJK). Latin-script
# detection is a statistical probability: genuine German detects at 1.0, while a
# correctly-detected but ambiguous Latin string dips to 0.86, and a short English
# string mis-labelled as a European language scores low, so it must clear a
# floor. The floor is operator-tunable (ImportSettings.translation_min_confidence,
# default 0.90). A single-word mis-label can still read a confident 1.0; no
# floor catches that, so a use of the language should fail safe when it is wrong.
CJK_LANGS = frozenset({"ja", "ko", "zh"})
DEFAULT_MIN_LATIN_CONFIDENCE = 0.90
# The fewest letters a Latin-script detection may rest on. Interpreter reports
# how many letters were behind each answer (/v1/detect's `chars`), and sound
# effects and a stray word ("GYA / HUH") come back confident in a language
# they are not. Below this many letters such a page has no trusted language;
# CJK is script-detected and needs no count.
MIN_LATIN_CHARS = 16


def primary_language(language: str | None) -> str:
    """A language tag's primary subtag, lower-cased: 'zh-CN' → 'zh'."""
    return (language or "").split("-", 1)[0].strip().lower()


def accepts_detection(
    language: str | None, confidence, min_confidence: float = DEFAULT_MIN_LATIN_CONFIDENCE,
    chars: int | None = None,
) -> bool:
    """Is Interpreter's detection sure enough to act on? CJK languages are
    trusted whatever the reported number; any other must clear
    `min_confidence` and, when Interpreter said how many letters it rested
    on, MIN_LATIN_CHARS. A missing confidence or count passes, so a service
    that omits the field never silently stops translation."""
    if primary_language(language) in CJK_LANGS:
        return True
    if chars is not None and chars < MIN_LATIN_CHARS:
        return False
    if confidence is None:
        return True
    return confidence >= min_confidence


def trusted_language(
    language: str | None, confidence, min_confidence: float = DEFAULT_MIN_LATIN_CONFIDENCE,
    chars: int | None = None,
) -> str | None:
    """The primary subtag of a detection that `accepts_detection` trusts, or
    None when there is no language or it isn't sure enough. 'und' (Interpreter
    could not tell) is no language."""
    code = primary_language(language)
    if not code or code == "und":
        return None
    return code if accepts_detection(code, confidence, min_confidence, chars) else None


def _url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}{path}"


# A shared session pools the keep-alive connection across the per-post sweep
# calls, and retries CONNECT failures only (connect=2, short backoff) — smoothing
# the instant a reverse proxy reloads. Status codes are deliberately NOT retried
# (status=0, raise_on_status=False): translate() maps 429/5xx → InterpreterUnavailable
# itself, and letting urllib3 retry a draining 503 would defeat the Retry-After
# backoff we honour upstream.
_retry = Retry(
    total=None, connect=2, read=0, redirect=0, status=0,
    backoff_factor=0.3, raise_on_status=False,
)
session = requests.Session()
_adapter = HTTPAdapter(max_retries=_retry)
session.mount("http://", _adapter)
session.mount("https://", _adapter)


def health(base_url: str, *, timeout: float = 5.0) -> bool:
    """True iff the service can translate now. A `/v1/health` that reports
    engines must report its LLM engine up; without `/v1` (404), LibreTranslate's
    `/health` answering 200 with status "ok" (or no status) counts. Any error
    (unset URL, network, other status) → False, so the sweep no-ops rather than
    raising."""
    if not base_url:
        return False
    try:
        r = session.get(_url(base_url, "/v1/health"), timeout=timeout)
        if r.status_code == 404:
            r = session.get(_url(base_url, "/health"), timeout=timeout)
            if r.status_code != 200:
                return False
            body = _json(r)
            return str(body.get("status", "ok")).lower() == "ok"
    except requests.RequestException:
        return False
    if r.status_code != 200:
        return False
    body = _json(r)
    if "engines" not in body:
        return True
    return bool((body.get("engines") or {}).get("llm"))


def _json(r) -> dict:
    """A response's JSON object, or {} when it has none."""
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def confidence_value(value) -> float | None:
    """A detection confidence as a 0-1 number. LibreTranslate reports a
    percentage (0-100); a value above 1 is read as one."""
    try:
        c = float(value)
    except (TypeError, ValueError):
        return None
    return c / 100 if c > 1 else c


class DetectUnsupported(Exception):
    """This Interpreter has no /v1/detect (it is older than the endpoint);
    ask for the language through translate instead."""


def letter_count(value) -> int | None:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def detect(
    texts: list[str], *, base_url: str, timeout: float = 60.0,
    candidates: list[str] | None = None, hints: dict[str, float] | None = None,
    about: dict | None = None,
) -> list[dict]:
    """Each text's language without translating it, in one call:
    [{"language", "confidence", "chars"}] in the same order and length as
    `texts`. `chars` is how many letters the answer rests on; 'und' at 0.0
    means the text had none. Interpreter answers without its translation
    engines, so this works while they are down.

    `candidates` (the only languages the answer may be) and `hints` (how
    likely each is) apply to every text in the call; see
    services/language_context. An Interpreter older than 1.2.0 ignores them.
    `about`, when given, is filled with Interpreter's own description of
    itself from the answer (its `version` among it).

    Raises DetectUnsupported when Interpreter has no /v1/detect (404),
    InterpreterUnavailable on a connection error / 429 / 5xx, and
    InterpreterBadRequest on a 400 or an answer that does not match the
    texts sent."""
    if not texts:
        return []
    try:
        body: dict = {"q": list(texts)}
        if candidates:
            body["candidates"] = list(candidates)
        if hints:
            body["hints"] = dict(hints)
        r = session.post(_url(base_url, "/v1/detect"), json=body, timeout=timeout)
    except requests.RequestException as e:
        raise InterpreterUnavailable(str(e)) from e
    if r.status_code == 404:
        raise DetectUnsupported("interpreter has no /v1/detect")
    if r.status_code == 400:
        raise InterpreterBadRequest((r.json() or {}).get("error", "bad request"))
    if r.status_code == 429 or r.status_code >= 500:
        raise InterpreterUnavailable(
            f"interpreter unavailable (HTTP {r.status_code})",
            retry_after=parse_retry_after(r.headers.get("Retry-After")),
        )
    r.raise_for_status()
    answer = r.json() or {}
    if about is not None and isinstance(answer.get("interpreter"), dict):
        about.update(answer["interpreter"])
    found = answer.get("detections")
    if not isinstance(found, list) or len(found) != len(texts):
        raise InterpreterBadRequest(
            f"detect answered {len(found) if isinstance(found, list) else 'no'} "
            f"detections for {len(texts)} texts"
        )
    return [
        {
            "language": (d or {}).get("language"),
            "confidence": confidence_value((d or {}).get("confidence")),
            "chars": letter_count((d or {}).get("chars")),
        }
        for d in found
    ]


def translate(
    texts: list[str], *, base_url: str, target: str = "en",
    source: str = "auto", timeout: float = 120.0,
) -> dict:
    """Translate a batch. Returns::

        {"translations": [str, ...],        # SAME order & length as `texts`
         "detected_lang": str | None,       # aggregate: describes the FIRST item
         "detected_confidence": float | None,  # detector's confidence, if given
         "engine": str | None,
         "engine_version": str | None}

    Interpreter batch metadata is aggregate (first item only) — fine for one
    post's ``[title, description]`` batch since they share a language. Passthrough
    items (already target-language / emoji-only) come back UNCHANGED in their
    slot. Raises InterpreterUnavailable on a connection error / 429 / 5xx (retry
    later, honouring Retry-After), InterpreterBadRequest on 400.
    """
    if not texts:
        return {"translations": [], "detected_lang": None,
                "detected_confidence": None,
                "engine": None, "engine_version": None}
    body = {"q": texts[0] if len(texts) == 1 else list(texts), "source": source,
            "target": target, "engine": "auto"}
    try:
        r = session.post(_url(base_url, "/v1/translate"), json=body, timeout=timeout)
        if r.status_code == 404:
            r = session.post(_url(base_url, "/translate"), json=body, timeout=timeout)
    except requests.RequestException as e:
        raise InterpreterUnavailable(str(e)) from e
    if r.status_code == 400:
        raise InterpreterBadRequest((r.json() or {}).get("error", "bad request"))
    # A gracefully-draining service — often behind a reverse proxy — returns 429
    # or a 5xx gateway error (502/503/504), not always a clean 503. Treat every
    # one as "unavailable, retry later" and honour any Retry-After it sends, so a
    # rolling Interpreter restart interrupts the sweep cleanly (instead of raising
    # an opaque HTTPError) and resumes exactly when the service says it's ready.
    if r.status_code == 429 or r.status_code >= 500:
        raise InterpreterUnavailable(
            f"interpreter unavailable (HTTP {r.status_code})",
            retry_after=parse_retry_after(r.headers.get("Retry-After")),
        )
    r.raise_for_status()
    body = r.json() or {}
    out = body.get("translatedText")
    # q was an array → translatedText is an array (same order & length). Guard a
    # scalar reply just in case (shouldn't happen for an array q).
    if not isinstance(out, list):
        out = [out]
    interp = body.get("interpreter") or {}
    detected = body.get("detectedLanguage") or {}
    # A list of texts may get one detection per text; the first describes the
    # first text, as a single aggregate does.
    if isinstance(detected, list):
        detected = detected[0] if detected else {}
    return {
        "translations": out,
        "detected_lang": detected.get("language"),
        "detected_confidence": confidence_value(detected.get("confidence")),
        "engine": interp.get("engine"),
        "engine_version": interp.get("engine_version"),
    }


class PictureRefused(Exception):
    """Interpreter will not read this one picture: it can't decode it, it is
    too large in bytes (413) or in pixels, or the read took longer than the
    caller waits. Another picture may still be read; record the reason and
    move on rather than retrying it."""


def ocr(
    image: bytes, *, filename: str, base_url: str, timeout: float = 300.0,
    candidates: list[str] | None = None, hints: dict[str, float] | None = None,
) -> dict:
    """Read the text in one picture with Interpreter's /v1/ocr, mode auto:
    the original file's bytes go up, and its answer comes back as sent
    ({regions: [{text, bbox: [x, y, w, h] in pixels, confidence}], text_found,
    language: {language, confidence, chars}, ocr: {engine_version,
    duration_ms}, interpreter: {version}}).

    `candidates` (the only languages the page's language may be) and `hints`
    (how likely each is) steer Interpreter's vote on the page's language,
    which reads the image and keeps drawn sound effects out of it.

    Raises PictureRefused for a 400 or 413 and for a read that runs past
    `timeout`: those concern this picture. Raises InterpreterUnavailable on a
    connection error, 429 or 5xx (retry later, honouring Retry-After)."""
    form: dict[str, str] = {"mode": "auto"}
    if candidates:
        form["candidates"] = ",".join(candidates)
    if hints:
        form["hints"] = ",".join(f"{lang}:{weight:g}" for lang, weight in hints.items())
    try:
        r = session.post(
            _url(base_url, "/v1/ocr"), data=form,
            files={"file": (filename, image)}, timeout=timeout,
        )
    except requests.ReadTimeout as e:
        # The service took the picture and is still reading it: this picture
        # is the problem. A connect timeout is the service's, and is retried.
        raise PictureRefused(f"no answer within {timeout:g} s") from e
    except requests.RequestException as e:
        raise InterpreterUnavailable(str(e)) from e
    if r.status_code in (400, 413):
        detail = _json(r).get("detail") or _json(r).get("error") or f"HTTP {r.status_code}"
        raise PictureRefused(f"HTTP {r.status_code}: {detail}"[:500])
    if r.status_code == 429 or r.status_code >= 500:
        raise InterpreterUnavailable(
            f"interpreter unavailable (HTTP {r.status_code})",
            retry_after=parse_retry_after(r.headers.get("Retry-After")),
        )
    r.raise_for_status()
    return _json(r)
