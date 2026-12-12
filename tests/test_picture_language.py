"""Each picture's language: the sweep sends the lines read from a picture to
Interpreter and keeps the language and confidence it reports, as reported.
It runs only while text reading and translation are on, one run at a time,
and hands on to a fresh run when Interpreter is busy or its time is spent."""
import pytest
from sqlalchemy import select

from backend.app.models import ImportSettings, MLSettings, PictureText
from backend.app.services import interpreter_client as ic
from backend.app.services.ml.picture_text import MAX_LANGUAGE_CHARS, readable_text
from backend.app.tasks import translation
from backend.app.tasks.translation import detect_picture_languages
from tests.doubles import bound_session_factory as _sf
from tests.factories import make_image

BOX = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.2], [0.1, 0.2]]


def _line(text, score=0.95):
    return {"text": text, "score": score, "box": BOX}


def test_only_sure_lines_with_two_letters_are_sent():
    lines = [
        _line("その身体だけな"),
        _line("12"),                 # a page number
        _line("!"),                  # a stray mark
        _line("A"),                  # one letter
        _line("HELLO", score=0.5),   # read unsure
        _line("Yeah.."),
    ]
    assert readable_text(lines) == "その身体だけな\nYeah.."


def test_a_long_page_is_cut_before_it_is_sent():
    assert len(readable_text([_line("word " * 1000)])) == MAX_LANGUAGE_CHARS


def test_a_reading_with_no_sure_line_sends_nothing():
    assert readable_text([_line("..."), _line("ab", score=0.1)]) == ""


# --- The sweep -----------------------------------------------------------------


def _reading(db, sha, lines, reader="ppocr"):
    pic = make_image(db, sha * 32)
    row = PictureText(
        image_record_id=pic.id, reader=reader, model="m", lines=lines,
        text="\n".join(line["text"] for line in lines),
    )
    db.add(row)
    db.flush()
    return row


def _turn_on(db, *, reading=True, translation_on=True):
    ml = db.execute(select(MLSettings).where(MLSettings.id == 1)).scalar_one()
    ml.text_reading_enabled = reading
    cfg =db.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    cfg.translation_enabled = translation_on
    cfg.interpreter_base_url = "http://interpreter.example.lan"
    db.flush()


def _interpreter(monkeypatch, db_sync, answer=None, detect=None):
    """Point the sweep at the test's session and a stand-in Interpreter that
    answers `answer(text)` and records what it was sent. Without `detect` it
    is an Interpreter older than /v1/detect, asked through translate; with
    it, detect(texts) answers each chunk and the calls are recorded."""
    sent = []

    def detect_call(texts, **kw):
        if detect is None:
            raise ic.DetectUnsupported("no /v1/detect")
        sent.append(("detect", list(texts)))
        return detect(texts)

    monkeypatch.setattr(translation.ic, "detect", detect_call)
    monkeypatch.setattr(translation, "_sync_session_factory", lambda: _sf(db_sync))
    monkeypatch.setattr(translation.ic, "health", lambda *a, **k: True)

    def translate(texts, **kw):
        sent.append((texts, kw))
        return answer(texts[0]) if answer else {
            "translations": texts, "detected_lang": "ja", "detected_confidence": 0.97,
            "engine": "llm", "engine_version": "v1",
        }

    monkeypatch.setattr(translation.ic, "translate", translate)
    requeued = []
    monkeypatch.setattr(
        detect_picture_languages, "apply_async", lambda *a, **k: requeued.append(k),
    )
    return sent, requeued


@pytest.mark.integration
def test_each_reading_keeps_what_interpreter_reported(db_sync, monkeypatch):
    def answer(text):
        if text.startswith("GYA"):
            # Confidently wrong on a few words: stored as reported, because
            # the confidence a use needs is that use's call.
            return {"translations": [text], "detected_lang": "de",
                    "detected_confidence": 1.0, "engine": "llm", "engine_version": "v1"}
        return {"translations": [text], "detected_lang": "en",
                "detected_confidence": 0.99, "engine": "none", "engine_version": ""}

    sent, _ = _interpreter(monkeypatch, db_sync, answer)
    _turn_on(db_sync)
    short = _reading(db_sync, "a1", [_line("GYA"), _line("HUH")])
    dialogue = _reading(db_sync, "a2", [_line("Yeah.."), _line("7")])
    silent = _reading(db_sync, "a3", [_line("!!")])
    other_reader = _reading(db_sync, "a4", [_line("ことば")], reader="manga-ocr")
    db_sync.commit()

    assert detect_picture_languages().startswith("ok — asked=2")
    # Only the sure lines go, and with source "auto" so Interpreter detects.
    assert [texts for texts, _ in sent] == [["GYA\nHUH"], ["Yeah.."]]
    assert all(kw["source"] == "auto" for _, kw in sent)

    for row in (short, dialogue, silent, other_reader):
        db_sync.refresh(row)
    assert (short.language, short.language_confidence, short.language_engine) == ("de", 1.0, "llm")
    assert (dialogue.language, dialogue.language_engine) == ("en", "none")
    # Nothing worth asking about: checked, with no language.
    assert silent.language is None and silent.language_checked_at is not None
    # Only PP-OCRv5's reading is asked about.
    assert other_reader.language_checked_at is None

    # Run again: nothing left to ask.
    sent.clear()
    assert detect_picture_languages().startswith("ok — asked=0")
    assert sent == []


@pytest.mark.integration
def test_a_picture_the_translation_service_has_read_is_not_asked_about(db_sync, monkeypatch):
    # The service named the page's language when it read the picture.
    sent, _ = _interpreter(monkeypatch, db_sync)
    _turn_on(db_sync)
    agent = _reading(db_sync, "b1", [_line("Yeah..")])
    db_sync.add(PictureText(
        image_record_id=agent.image_record_id, reader="interpreter", model="m",
        text="Yeah..", language="en", language_confidence=0.99,
    ))
    db_sync.commit()

    assert detect_picture_languages().startswith("ok — asked=0")
    assert sent == []
    db_sync.refresh(agent)
    assert agent.language_checked_at is None


@pytest.mark.integration
@pytest.mark.parametrize(("reading", "translation_on", "why"), [
    (False, True, "text reading off"),
    (True, False, "disabled"),
])
def test_nothing_is_asked_while_reading_or_translation_is_off(
    db_sync, monkeypatch, reading, translation_on, why,
):
    sent, _ = _interpreter(monkeypatch, db_sync)
    _turn_on(db_sync, reading=reading, translation_on=translation_on)
    row = _reading(db_sync, "b1", [_line("Yeah..")])
    db_sync.commit()

    assert detect_picture_languages().startswith(why)
    assert sent == []
    db_sync.refresh(row)
    assert row.language_checked_at is None


@pytest.mark.integration
def test_a_busy_interpreter_leaves_the_picture_waiting_and_retries_when_told(
    db_sync, monkeypatch,
):
    def busy(text):
        raise ic.InterpreterUnavailable("draining", retry_after=40)

    _, requeued = _interpreter(monkeypatch, db_sync, busy)
    _turn_on(db_sync)
    row = _reading(db_sync, "c1", [_line("Yeah..")])
    db_sync.commit()

    assert detect_picture_languages().startswith("interrupted — asked=0 remaining=1")
    db_sync.refresh(row)
    assert row.language_checked_at is None
    assert requeued == [{"countdown": 40}]


@pytest.mark.integration
def test_a_run_out_of_time_hands_on_to_a_fresh_run(db_sync, monkeypatch):
    _, requeued = _interpreter(monkeypatch, db_sync)
    monkeypatch.setattr(translation, "_LANGUAGE_BUDGET_SECONDS", -1)
    _turn_on(db_sync)
    _reading(db_sync, "d1", [_line("Yeah..")])
    db_sync.commit()

    assert detect_picture_languages().startswith("budget — asked=0 remaining=1")
    assert requeued == [{"countdown": translation._RETRANSLATE_COUNTDOWN}]


@pytest.mark.integration
def test_a_second_run_steps_aside_while_one_is_working(db_sync, monkeypatch, _redis_markers):
    sent, _ = _interpreter(monkeypatch, db_sync)
    _turn_on(db_sync)
    _reading(db_sync, "e1", [_line("Yeah..")])
    db_sync.commit()
    _redis_markers.set(translation._LANGUAGE_LOCK, 1, nx=True, ex=60)

    assert detect_picture_languages() == "busy"
    assert sent == []


@pytest.mark.integration
def test_a_chunk_is_named_in_one_detect_call_with_the_letters_behind_each(db_sync, monkeypatch):
    def detect(texts):
        return [
            {"language": "so", "confidence": 1.0, "chars": 6} if t.startswith("GYA")
            else {"language": "ja", "confidence": 0.96, "chars": 7}
            for t in texts
        ]

    sent, _ = _interpreter(monkeypatch, db_sync, detect=detect)
    _turn_on(db_sync)
    shout = _reading(db_sync, "f1", [_line("GYA"), _line("HUH")])
    page = _reading(db_sync, "f2", [_line("その身体だけな")])
    silent = _reading(db_sync, "f3", [_line("!!")])
    db_sync.commit()

    assert detect_picture_languages().startswith("ok — asked=2")
    # One call for the chunk, only the readings with words in it.
    assert sent == [("detect", ["GYA\nHUH", "その身体だけな"])]
    for row in (shout, page, silent):
        db_sync.refresh(row)
    assert (shout.language, shout.language_chars, shout.language_engine) == ("so", 6, "detect")
    assert (page.language, page.language_confidence, page.language_chars) == ("ja", 0.96, 7)
    assert silent.language is None and silent.language_checked_at is not None
    # Stored as reported; a use decides: six letters are too few to trust.
    assert ic.trusted_language(shout.language, shout.language_confidence, 0.9,
                               shout.language_chars) is None
