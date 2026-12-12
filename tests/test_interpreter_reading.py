"""Reading pictures with the translation service: each still picture's file is
sent to its /v1/ocr once, and its reading is kept as the picture's
'interpreter' row beside the GPU agent's, with the page's language as the
service named it. A picture it refuses is kept with the reason and not sent
again; a busy service leaves the rest waiting until it says to come back.
A file over the service's upload limit is sent as a copy that fits under it."""
import io

import pytest
from PIL import Image
from sqlalchemy import select

from backend.app.models import ImportSettings, MLSettings, PictureText
from backend.app.services import interpreter_client as ic
from backend.app.services.ml.picture_text import (
    INTERPRETER,
    interpreter_lines,
    interpreter_row,
)
from backend.app.tasks import translation
from backend.app.tasks.translation import read_pictures_with_interpreter
from tests.doubles import bound_session_factory as _sf
from tests.factories import encoded_picture, make_image, noise_picture

# The shape /v1/ocr answers in (the service's contract, 1.23): regions are
# whole text blocks with a pixel box [x, y, w, h], and the page's language is
# voted from them.
ANSWER = {
    "regions": [
        {"text": "Where are we going?", "bbox": [100, 50, 300, 80], "confidence": 0.97,
         "language": None},
        {"text": "Home.", "bbox": [500, 600, 100, 40], "confidence": 0.62, "language": None},
    ],
    "full_text": "Where are we going?\nHome.",
    "text_found": True,
    "language": {"language": "en", "confidence": 0.98, "chars": 20},
    "ocr": {"engine": "general", "engine_version": "paddleocr:det+rec",
            "mode": "general", "duration_ms": 1840},
    "interpreter": {"duration_ms": 1846, "version": "1.23.1", "context": None},
}
NO_TEXT = {
    "regions": [], "full_text": "", "text_found": False,
    "language": {"language": "und", "confidence": 0.0, "chars": 0},
    "ocr": {"engine": "general", "engine_version": "paddleocr:det+rec", "duration_ms": 800},
    "interpreter": {"version": "1.23.1"},
}


def test_a_region_box_becomes_four_corners_in_fractions_of_the_picture():
    lines = interpreter_lines(ANSWER["regions"], 1000, 800)
    assert lines[0] == {
        "text": "Where are we going?", "score": 0.97,
        "box": [[0.1, 0.0625], [0.4, 0.0625], [0.4, 0.1625], [0.1, 0.1625]],
    }
    assert [line["text"] for line in lines] == ["Where are we going?", "Home."]


def test_a_box_past_the_edge_is_held_to_the_picture_and_bad_regions_are_left_out():
    regions = [
        {"text": "EDGE", "bbox": [900, 700, 300, 300], "confidence": 0.9},
        {"text": "no box", "confidence": 0.9},
        {"text": "", "bbox": [0, 0, 10, 10], "confidence": 0.9},
        "not a region",
    ]
    assert interpreter_lines(regions, 1000, 800) == [
        {"text": "EDGE", "score": 0.9,
         "box": [[0.9, 0.875], [1.0, 0.875], [1.0, 1.0], [0.9, 1.0]]},
    ]
    # Without the picture's size there is nowhere to place a box.
    assert interpreter_lines(ANSWER["regions"], None, 800) == []


def test_the_row_keeps_the_text_the_versions_and_the_language_as_named():
    row = interpreter_row(ANSWER, 1000, 800)
    assert row["text"] == "Where are we going?\nHome."
    assert row["model"] == "paddleocr:det+rec · Interpreter 1.23.1"
    assert row["seconds"] == 1.84
    assert (row["language"], row["language_confidence"], row["language_chars"]) == ("en", 0.98, 20)
    assert row["language_engine"] == "ocr"
    assert row["language_checked_at"] is not None
    assert row["error"] is None


def test_a_picture_with_no_text_is_read_with_no_lines_and_no_language():
    row = interpreter_row(NO_TEXT, 1000, 800)
    assert (row["lines"], row["text"], row["language"]) == ([], "", None)
    assert row["error"] is None


# --- The sweep -----------------------------------------------------------------


def _turn_on(db, *, on=True, address="http://interpreter.example.lan"):
    ml = db.execute(select(MLSettings).where(MLSettings.id == 1)).scalar_one()
    ml.text_reading_interpreter_enabled = on
    cfg = db.execute(select(ImportSettings).where(ImportSettings.id == 1)).scalar_one()
    cfg.interpreter_base_url = address
    db.flush()


def _picture(db, tmp_path, sha, **overrides):
    path = tmp_path / f"{sha * 32}.jpg"
    path.write_bytes(b"picture " + sha.encode())
    fields = {"path": str(path), "width": 1000, "height": 800, **overrides}
    return make_image(db, sha * 32, **fields)


def _service(monkeypatch, db_sync, answer=lambda data: ANSWER):
    """Point the sweep at the test's session and a stand-in service that
    answers `answer(file bytes)` and records each call's file and context."""
    sent = []

    def ocr(data, **kw):
        sent.append((data, kw))
        return answer(data)

    monkeypatch.setattr(translation.ic, "ocr", ocr)
    monkeypatch.setattr(translation, "_sync_session_factory", lambda: _sf(db_sync))
    requeued = []
    monkeypatch.setattr(
        read_pictures_with_interpreter, "apply_async", lambda *a, **k: requeued.append(k),
    )
    return sent, requeued


def _rows(db):
    db.expire_all()
    return {
        r.image_record_id: r
        for r in db.execute(
            select(PictureText).where(PictureText.reader == INTERPRETER)
        ).scalars()
    }


@pytest.mark.integration
def test_each_still_picture_is_read_once_and_kept_beside_the_agents(
    db_sync, monkeypatch, tmp_path,
):
    sent, _ = _service(monkeypatch, db_sync)
    _turn_on(db_sync)
    page = _picture(db_sync, tmp_path, "r1")
    _picture(db_sync, tmp_path, "r2", mime="video/mp4")
    db_sync.add(PictureText(image_record_id=page.id, reader="ppocr", model="m", text="old"))
    db_sync.commit()

    assert read_pictures_with_interpreter() == "ok — read=1 remaining=0"
    # The original file goes up. A library that knows too few pages' languages
    # sends no candidates, as for the language sweep.
    assert [data for data, _ in sent] == [b"picture r1"]
    assert sent[0][1]["candidates"] is None
    assert sent[0][1]["filename"] == "r1" * 32 + ".jpg"
    rows = _rows(db_sync)
    assert list(rows) == [page.id]
    assert rows[page.id].text == "Where are we going?\nHome."
    assert rows[page.id].language == "en"
    # The agent's reading is left as it was.
    agent = db_sync.execute(
        select(PictureText.text).where(PictureText.reader == "ppocr")
    ).scalar_one()
    assert agent == "old"

    # A second run finds nothing left to read.
    assert read_pictures_with_interpreter() == "ok — read=0 remaining=0"
    assert len(sent) == 1


@pytest.mark.integration
def test_a_refused_picture_is_kept_with_its_reason_and_not_sent_again(
    db_sync, monkeypatch, tmp_path,
):
    def answer(data):
        if data == b"picture s1":
            raise ic.PictureRefused("HTTP 413: too large")
        return ANSWER

    sent, _ = _service(monkeypatch, db_sync, answer)
    _turn_on(db_sync)
    big = _picture(db_sync, tmp_path, "s1")
    gone = make_image(db_sync, "s2" * 32, path=str(tmp_path / "missing.jpg"))
    fine = _picture(db_sync, tmp_path, "s3")
    db_sync.commit()

    assert read_pictures_with_interpreter() == "ok — read=3 remaining=0"
    rows = _rows(db_sync)
    assert rows[big.id].error == "HTTP 413: too large"
    assert rows[gone.id].error.startswith("file not readable")
    assert (rows[big.id].text, rows[gone.id].text) == ("", "")
    assert rows[fine.id].error is None
    # The missing file is never sent; neither is anything a second time.
    assert read_pictures_with_interpreter() == "ok — read=0 remaining=0"
    assert len(sent) == 2


def test_a_file_within_the_limit_is_sent_as_it_is():
    data = encoded_picture(noise_picture("RGB", (40, 30)), "PNG")
    assert translation._fit_for_reading(data, "page.png", 40, 30) == (data, "page.png", 40, 30)


def test_a_file_over_the_limit_is_sent_as_a_copy_under_it_measured_as_the_copy(monkeypatch):
    monkeypatch.setattr(translation, "_READ_MAX_BYTES", 60_000)
    data = encoded_picture(noise_picture("RGB", (300, 200)), "PNG")
    assert len(data) > 60_000

    body, name, width, height = translation._fit_for_reading(data, "page.png", 3000, 2000)
    assert len(body) <= 60_000
    assert name == "page.jpg"
    with Image.open(io.BytesIO(body)) as copy:
        assert (width, height) == copy.size


def test_an_animation_over_the_limit_is_sent_as_its_first_frame(monkeypatch):
    monkeypatch.setattr(translation, "_READ_MAX_BYTES", 20_000)
    frames = [noise_picture("RGB", (200, 200), seed=i).convert("P") for i in range(2)]
    data = encoded_picture(frames[0], "GIF", save_all=True, append_images=frames[1:])
    assert len(data) > 20_000

    body, name, width, height = translation._fit_for_reading(data, "loop.gif", 200, 200)
    assert len(body) <= 20_000
    assert name == "loop.jpg"
    with Image.open(io.BytesIO(body)) as copy:
        assert not getattr(copy, "is_animated", False)
        assert (width, height) == copy.size


def test_a_file_over_the_limit_that_is_not_a_picture_cannot_be_sent(monkeypatch):
    monkeypatch.setattr(translation, "_READ_MAX_BYTES", 50)
    assert translation._fit_for_reading(b"not a picture " * 10, "page.png", 10, 10) is None


@pytest.mark.integration
def test_a_large_picture_is_read_from_its_copy_with_boxes_placed_on_the_copy(
    db_sync, monkeypatch, tmp_path,
):
    sent, _ = _service(monkeypatch, db_sync)
    monkeypatch.setattr(translation, "_READ_MAX_BYTES", 60_000)
    _turn_on(db_sync)
    path = tmp_path / ("y1" * 32 + ".png")
    path.write_bytes(encoded_picture(noise_picture("RGB", (300, 200)), "PNG"))
    # Recorded at another size than the copy, so a box placed with the
    # recorded size lands in the wrong place.
    big = make_image(db_sync, "y1" * 32, path=str(path), width=3000, height=2000,
                     mime="image/png")
    db_sync.commit()

    assert read_pictures_with_interpreter() == "ok — read=1 remaining=0"
    body, kw = sent[0]
    assert len(body) <= 60_000
    assert kw["filename"] == "y1" * 32 + ".jpg"
    with Image.open(io.BytesIO(body)) as copy:
        size = copy.size
    row = _rows(db_sync)[big.id]
    assert row.error is None
    assert row.lines == interpreter_lines(ANSWER["regions"], *size)


@pytest.mark.integration
def test_a_busy_service_leaves_the_pictures_waiting_and_comes_back_when_told(
    db_sync, monkeypatch, tmp_path,
):
    def busy(data):
        raise ic.InterpreterUnavailable("draining", retry_after=40)

    _, requeued = _service(monkeypatch, db_sync, busy)
    _turn_on(db_sync)
    _picture(db_sync, tmp_path, "u1")
    db_sync.commit()

    assert read_pictures_with_interpreter() == "interrupted — read=0 remaining=1"
    assert _rows(db_sync) == {}
    assert requeued == [{"countdown": 40}]


@pytest.mark.integration
def test_a_run_out_of_time_hands_on_to_a_fresh_run(db_sync, monkeypatch, tmp_path):
    _, requeued = _service(monkeypatch, db_sync)
    monkeypatch.setattr(translation, "_READ_BUDGET_SECONDS", -1)
    _turn_on(db_sync)
    _picture(db_sync, tmp_path, "v1")
    db_sync.commit()

    assert read_pictures_with_interpreter() == "budget — read=0 remaining=1"
    assert requeued == [{"countdown": translation._RETRANSLATE_COUNTDOWN}]


@pytest.mark.integration
@pytest.mark.parametrize("on, address, why", [
    (False, "http://interpreter.example.lan", "off"),
    (True, "", "no translation service address"),
])
def test_nothing_is_sent_while_the_switch_is_off_or_there_is_no_address(
    db_sync, monkeypatch, tmp_path, on, address, why,
):
    sent, _ = _service(monkeypatch, db_sync)
    _turn_on(db_sync, on=on, address=address)
    _picture(db_sync, tmp_path, "w1")
    db_sync.commit()

    assert read_pictures_with_interpreter().startswith(why)
    assert sent == []


@pytest.mark.integration
def test_a_second_run_steps_aside_while_one_is_working(
    db_sync, monkeypatch, tmp_path, _redis_markers,
):
    sent, _ = _service(monkeypatch, db_sync)
    _turn_on(db_sync)
    _picture(db_sync, tmp_path, "x1")
    db_sync.commit()
    _redis_markers.set(translation._READ_LOCK, 1, nx=True, ex=60)

    assert read_pictures_with_interpreter() == "busy"
    assert sent == []


# --- The switch ------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.asyncio
async def test_turning_the_switch_on_starts_reading(client, monkeypatch):
    started = []
    monkeypatch.setattr(read_pictures_with_interpreter, "delay", lambda: started.append(1))

    on = await client.patch("/api/ml/settings", json={"text_reading_interpreter_enabled": True})
    assert on.status_code == 200
    assert (await on.get_json())["text_reading_interpreter_enabled"] is True
    assert started == [1]

    # Saving it again while on starts nothing more; turning it off starts nothing.
    await client.patch("/api/ml/settings", json={"text_reading_interpreter_enabled": True})
    await client.patch("/api/ml/settings", json={"text_reading_interpreter_enabled": False})
    assert started == [1]

    bad = await client.patch("/api/ml/settings", json={"text_reading_interpreter_enabled": "yes"})
    assert bad.status_code == 400
