"""The agent's text reader and its place among the job families: lines come
back with boxes as fractions of the picture, a reader that loaded on the CPU
fails the job instead of crawling, and text jobs get the card to themselves.
RapidOCR itself needs the GPU build, so it is replaced here."""
import sys
import threading
import types

import pytest

from agent.fc_agent import accel, gpumem, ocr, worker


class _Result:
    def __init__(self, boxes, txts, scores):
        self.boxes, self.txts, self.scores = boxes, txts, scores


class _Session:
    def __init__(self, provider):
        self.session = self
        self._provider = provider

    def get_providers(self):
        return [self._provider, "CPUExecutionProvider"]


class _Engine:
    """Stands in for RapidOCR: reads one line, on the given provider."""

    def __init__(self, provider="CUDAExecutionProvider"):
        self.text_det = type("Det", (), {"session": _Session(provider)})()
        self.text_rec = type("Rec", (), {"session": _Session(provider)})()

    def __call__(self, image, **kw):
        return _Result([[[10, 20], [110, 20], [110, 40], [10, 40]]], ("HELLO",), (0.97,))


class _Image:
    width, height = 200, 100

    def convert(self, mode):
        return self


@pytest.fixture(autouse=True)
def _fresh_reader(monkeypatch):
    monkeypatch.setattr(ocr, "_engine", None)
    monkeypatch.setattr(ocr, "_model", "")
    monkeypatch.setattr(ocr, "_read_side", ocr.READ_SIDE)
    monkeypatch.setattr(ocr, "_unchecked", set())
    monkeypatch.setattr(accel, "LAST", {})
    monkeypatch.setattr(gpumem, "budget_mb", lambda reading=None: None)
    monkeypatch.setattr(gpumem, "release_torch_cache", lambda: None)


def test_lines_carry_their_box_as_fractions_of_the_picture():
    result = _Result(
        [[[10, 20], [110, 20], [110, 40], [10, 40]], [[0, 0], [1, 0], [1, 1], [0, 1]]],
        ("ONLY", "  "), (0.9, 0.4),
    )
    lines = ocr.lines_from(result, 200, 100)
    assert lines == [{
        "text": "ONLY", "score": 0.9,
        "box": [[0.05, 0.2], [0.55, 0.2], [0.55, 0.4], [0.05, 0.4]],
    }]


def test_a_picture_with_no_text_reads_as_no_lines():
    assert ocr.lines_from(_Result(None, None, None), 200, 100) == []


def test_a_reader_on_the_gpu_reads_and_reports_cuda(monkeypatch):
    monkeypatch.setattr(ocr, "_load", lambda: (_Engine(), "PP-OCRv5 test"))
    model, lines, seconds = ocr.read(_Image())
    assert model == "PP-OCRv5 test"
    assert [line["text"] for line in lines] == ["HELLO"]
    assert seconds >= 0
    assert accel.LAST["ocr"] == {"device": "cuda"}
    assert ocr.loaded()


def test_pages_are_read_one_at_a_time(monkeypatch):
    # The worker's threads share one engine; reading at once multiplies its
    # GPU memory and large pages fail.
    inside, most = [], []

    class _Slow(_Engine):
        def __call__(self, image, **kw):
            inside.append(1)
            most.append(len(inside))
            threading.Event().wait(0.05)
            inside.pop()
            return super().__call__(image, **kw)

    monkeypatch.setattr(ocr, "_load", lambda: (_Slow(), "m"))
    ocr.read(_Image())  # loads and checks the engine
    threads = [threading.Thread(target=ocr.read, args=(_Image(),)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert len(most) == 5
    assert max(most) == 1


class _Page:
    """A page with text lines at known places, (text, x0, y0, x1, y1) in its
    pixels; a crop of it remembers where it sits, so the engine below can
    answer with the lines inside the crop."""

    def __init__(self, width, height, lines, left=0, top=0):
        self.width, self.height = width, height
        self.lines, self.left, self.top = lines, left, top

    def convert(self, mode):
        return self

    def crop(self, box):
        left, top, right, bottom = box
        return _Page(right - left, bottom - top, self.lines, self.left + left, self.top + top)

    def resize(self, size):
        sx, sy = size[0] / self.width, size[1] / self.height
        return _Page(size[0], size[1], [
            (t, x0 * sx, y0 * sy, x1 * sx, y1 * sy) for t, x0, y0, x1, y1 in self.lines
        ])


class _TileEngine(_Engine):
    """Finds each line that lies wholly inside the piece it is given, in the
    piece's own pixels, as RapidOCR would."""

    def __init__(self):
        super().__init__()
        self.seen = []
        self.glanced = []
        self.flags = {"use_det": True, "use_cls": True, "use_rec": True}

    def __call__(self, image, **kw):
        # RapidOCR keeps each flag a call passes for the calls after it.
        self.flags.update({k: v for k, v in kw.items() if v is not None})
        if not self.flags["use_rec"]:
            # The glance: the detector alone on the shrunk page, finding
            # where each line is without reading it.
            self.glanced.append((image.width, image.height))
            boxes = [[[a, c], [b, c], [b, d], [a, d]] for _t, a, c, b, d in image.lines]
            return _Result(boxes, None, None)
        self.seen.append((image.width, image.height))
        boxes, texts = [], []
        for text, x0, y0, x1, y1 in image.lines:
            if (image.left <= x0 and x1 <= image.left + image.width
                    and image.top <= y0 and y1 <= image.top + image.height):
                a, b = x0 - image.left, x1 - image.left
                c, d = y0 - image.top, y1 - image.top
                boxes.append([[a, c], [b, c], [b, d], [a, d]])
                texts.append(text)
        return _Result(boxes, tuple(texts), tuple(0.9 for _ in texts))


def _read(monkeypatch, page):
    engine = _TileEngine()
    monkeypatch.setattr(ocr, "_load", lambda: (engine, "m"))
    _model, lines, _seconds = ocr.read(page)
    return engine, lines


def test_a_tall_page_is_read_at_full_size_in_tiles_and_each_line_kept_once(monkeypatch):
    # Read whole, RapidOCR would shrink 500×5000 to 200×2000 and read its
    # lettering at 40%. "B" sits in the overlap of two tiles and "C" crosses
    # the first tile's edge, so only the second reads it whole.
    page = _Page(500, 5000, [
        ("A", 0, 10, 500, 30), ("B", 0, 1100, 500, 1200),
        ("C", 0, 1900, 500, 2100), ("D", 0, 4900, 500, 4990),
    ])
    engine, lines = _read(monkeypatch, page)

    assert len(engine.seen) > 1
    assert all(max(w, h) <= ocr.READ_SIDE for w, h in engine.seen)
    assert [line["text"] for line in lines] == ["A", "B", "C", "D"]
    d = lines[-1]["box"]
    assert d[0] == pytest.approx([0.0, 0.98])
    assert d[2] == pytest.approx([1.0, 0.998])


def test_a_big_page_is_cut_both_ways(monkeypatch):
    # 3000×3000 would be read at two thirds of its size whole. "F" lies in
    # all four tiles' overlap and is kept by one.
    page = _Page(3000, 3000, [
        ("E", 100, 100, 400, 150), ("F", 1400, 1400, 1700, 1450), ("G", 2600, 2800, 2900, 2850),
    ])
    engine, lines = _read(monkeypatch, page)

    assert engine.seen == [(2000, 2000)] * 4
    assert sorted(line["text"] for line in lines) == ["E", "F", "G"]


def test_a_big_page_with_no_line_at_a_glance_is_not_read_in_tiles(monkeypatch):
    engine, lines = _read(monkeypatch, _Page(4000, 6000, []))
    assert engine.glanced == [(1333, 2000)]
    assert engine.seen == []
    assert lines == []


def test_a_big_page_is_glanced_at_once_before_its_tiles(monkeypatch):
    engine, lines = _read(monkeypatch, _Page(3000, 3000, [("F", 1400, 1400, 1700, 1450)]))
    assert engine.glanced == [(2000, 2000)]
    assert engine.seen == [(2000, 2000)] * 4
    assert [line["text"] for line in lines] == ["F"]


def test_only_the_tiles_that_touch_a_line_found_at_a_glance_are_read(monkeypatch):
    # 4000×4000 is nine tiles; "E" in the top-left corner touches only the
    # first, and the line at the right edge only the tiles of the last column.
    page = _Page(4000, 4000, [("E", 100, 100, 400, 150), ("R", 3700, 2500, 3900, 2550)])
    engine, lines = _read(monkeypatch, page)
    assert len(ocr.pieces(4000, 4000)) == 9
    assert engine.seen == [(2000, 2000)] * 3
    assert sorted(line["text"] for line in lines) == ["E", "R"]


def test_the_glance_leaves_the_reader_reading_the_pages_after_it(monkeypatch):
    # RapidOCR keeps a call's flags: after a glance (detector only) the next
    # page, glanced or not, must still be read.
    engine = _TileEngine()
    monkeypatch.setattr(ocr, "_load", lambda: (engine, "m"))
    ocr.read(_Page(3000, 3000, [("F", 1400, 1400, 1700, 1450)]))
    _model, lines, _seconds = ocr.read(_Page(1500, 1000, [("S", 0, 0, 100, 20)]))
    assert [line["text"] for line in lines] == ["S"]


def test_a_page_within_the_reading_size_is_read_whole_without_a_glance(monkeypatch):
    engine, lines = _read(monkeypatch, _Page(2000, 1500, [("A", 0, 0, 100, 20)]))
    assert engine.glanced == []
    assert engine.seen == [(2000, 1500)]
    assert [line["text"] for line in lines] == ["A"]


def test_a_page_within_the_reading_size_is_read_whole():
    whole = (float("-inf"), float("inf"), float("-inf"), float("inf"))
    assert ocr.pieces(2000, 1999) == [((0, 0, 2000, 1999), whole)]


def test_every_line_up_to_the_overlap_is_kept_once_by_a_span_that_holds_it_whole():
    length = 7777
    cut = ocr.spans(length)
    assert all(end - start <= ocr.READ_SIDE for start, end, _, _ in cut)
    assert cut[0][0] == 0 and cut[-1][1] == length
    for size in (10, ocr.PIECE_OVERLAP // 2, ocr.PIECE_OVERLAP):
        for a in range(0, length - size, 37):
            b = a + size
            centre = (a + b) / 2
            keepers = [(s, e) for s, e, lo, hi in cut if lo <= centre < hi]
            assert len(keepers) == 1, (a, b)
            s, e = keepers[0]
            assert s <= a and b <= e, (a, b, s, e)


_OOM = (
    "[ONNXRuntimeError] : 6 : RUNTIME_EXCEPTION : Non-zero status code returned while running "
    "Concat node. BFCArena::AllocateRawInternal Failed to allocate memory for requested buffer"
)


class _FullCard(_Engine):
    """An engine whose GPU memory pools are full: every read runs out."""

    def __call__(self, image, **kw):
        raise RuntimeError(_OOM)


def test_a_page_out_of_gpu_memory_is_read_again_by_a_fresh_reader(monkeypatch):
    built = []

    def load():
        engine = _FullCard() if not built else _Engine()
        built.append(engine)
        return engine, "m"

    monkeypatch.setattr(ocr, "_load", load)
    _model, lines, _seconds = ocr.read(_Image())
    assert len(built) == 2
    assert [line["text"] for line in lines] == ["HELLO"]
    assert ocr.loaded()


def test_a_reader_that_fits_no_tile_size_says_the_text_does_not_fit(monkeypatch):
    monkeypatch.setattr(ocr, "_load", lambda: (_FullCard(), "m"))
    with pytest.raises(ocr.DoesNotFit):
        ocr.read(_Page(3000, 3000, []))
    assert ocr.read_side() == ocr.MIN_READ_SIDE
    assert not ocr.loaded()


def test_a_card_that_cannot_spare_full_tiles_reads_in_smaller_ones_at_full_size(monkeypatch):
    # A card whose memory runs out on any tile with a side over 1000 px: the
    # reader shrinks its tiles until they fit, and every line is still read.
    read = []

    class _SmallCard(_TileEngine):
        def __call__(self, image, **kw):
            if max(image.width, image.height) > 1000:
                raise RuntimeError(_OOM)
            read.append((image.width, image.height))
            return super().__call__(image, **kw)

    monkeypatch.setattr(ocr, "_load", lambda: (_SmallCard(), "m"))
    page = _Page(3000, 3000, [
        ("E", 100, 100, 400, 150), ("F", 1400, 1400, 1700, 1450), ("G", 2600, 2800, 2900, 2850),
    ])
    _model, lines, _seconds = ocr.read(page)
    assert ocr.read_side() <= 1000
    assert read and all(max(w, h) <= 1000 for w, h in read)
    assert sorted(line["text"] for line in lines) == ["E", "F", "G"]


def test_a_card_with_room_for_full_tiles_still_shrinks_them_for_a_page_that_runs_out(
    monkeypatch, tmp_path,
):
    # The loader as it runs, with RapidOCR stood in for and a card that has
    # room for full tiles. Going back to full tiles on the reload that retries
    # a page undid each smaller size before it was tried: the reader loaded
    # and ran out about once a second, for minutes, on one page.
    class _SmallCard(_TileEngine):
        def __call__(self, image, **kw):
            if max(image.width, image.height) > 1000:
                raise RuntimeError(_OOM)
            return super().__call__(image, **kw)

    loads = []

    def build(params):
        loads.append(params)
        if len(loads) > 20:
            raise AssertionError("the reader was loaded again and again for one page")
        return _SmallCard()

    fake = types.ModuleType("rapidocr")
    fake.__version__ = "test"
    for name in ("LangDet", "LangRec", "ModelType", "OCRVersion"):
        setattr(fake, name, types.SimpleNamespace(CH="ch", SERVER="server", PPOCRV5="v5"))
    fake.RapidOCR = build
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    monkeypatch.setitem(sys.modules, "onnxruntime", types.ModuleType("onnxruntime"))
    monkeypatch.setattr(ocr, "MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(gpumem, "budget_mb", lambda reading=None: 6000.0)

    page = _Page(3000, 3000, [
        ("E", 100, 100, 400, 150), ("F", 1400, 1400, 1700, 1450), ("G", 2600, 2800, 2900, 2850),
    ])
    _model, lines, _seconds = ocr.read(page)
    assert ocr.read_side() <= 1000
    assert sorted(line["text"] for line in lines) == ["E", "F", "G"]


def test_a_long_strip_is_read_in_all_its_tiles_without_a_glance(monkeypatch):
    # Shrunk to 200×2000 for a glance, 800×8000 would be scaled back up by the
    # detector to 736×7360, past what a full tile takes.
    engine, lines = _read(monkeypatch, _Page(800, 8000, [("A", 0, 10, 800, 30)]))
    assert engine.glanced == []
    assert len(engine.seen) == len(ocr.pieces(800, 8000))
    assert [line["text"] for line in lines] == ["A"]


def test_a_failure_that_is_not_memory_is_not_retried(monkeypatch):
    built = []

    class _Broken(_Engine):
        def __call__(self, image, **kw):
            raise ValueError("bad page")

    def load():
        built.append(1)
        return _Broken(), "m"

    monkeypatch.setattr(ocr, "_load", load)
    with pytest.raises(ValueError, match="bad page"):
        ocr.read(_Image())
    assert len(built) == 1


def test_a_failed_job_keeps_the_end_of_a_long_error():
    trace = "Traceback (most recent call last):\n" + "  frame\n" * 200 + "Failed to allocate memory"
    kept = worker.brief(trace, 500)
    assert len(kept) <= 500
    assert kept.startswith("Traceback")
    assert kept.endswith("Failed to allocate memory")
    assert worker.brief("short", 500) == "short"


def test_a_reader_that_loaded_on_the_cpu_fails_and_unloads(monkeypatch):
    monkeypatch.setattr(ocr, "_load", lambda: (_Engine("CPUExecutionProvider"), "m"))
    with pytest.raises(ocr.NotOnGpu):
        ocr.read(_Image())
    assert accel.LAST["ocr"]["device"] == "cpu"
    assert not ocr.loaded()


def test_a_recogniser_not_built_yet_is_not_read_as_off_the_gpu(monkeypatch):
    # RapidOCR builds its recogniser on the first call with a line to read: a
    # fresh reader's first page with no text leaves it None. That page is not
    # failed, and the recogniser is checked once it is built.
    class _NoText(_Engine):
        def __call__(self, image, **kw):
            return _Result(None, None, None)

    engine = _NoText()
    engine.text_rec = None
    monkeypatch.setattr(ocr, "_load", lambda: (engine, "m"))
    _model, lines, _seconds = ocr.read(_Image())
    assert lines == []
    assert accel.LAST["ocr"] == {"device": "cuda"}

    engine.text_rec = type("Rec", (), {"session": _Session("CPUExecutionProvider")})()
    with pytest.raises(ocr.NotOnGpu):
        ocr.read(_Image())
    assert accel.LAST["ocr"]["device"] == "cpu"
    assert not ocr.loaded()


def _bare_worker(leases: dict) -> worker.Worker:
    """A Worker with only what family switching reads; `leases` maps a family
    to the jobs a lease of it returns."""
    w = worker.Worker.__new__(worker.Worker)
    asked = []

    def lease(batch, tasks, family=None):
        asked.append(family)
        assert "text" in tasks
        return leases.get(family, [])

    w.client = type("C", (), {"lease": staticmethod(lease)})()
    w.cfg = type("Cfg", (), {"batch_size": 4})()
    w._family = worker.PICTURES
    w._pictures_checked = 0.0
    w._fam_active = dict.fromkeys(worker.FAMILIES, 0)
    w._fam_cv = threading.Condition()
    w._loaded_family = None
    w._asked = asked
    w._skipped = {}
    w._skip_until = {}
    w._failure_run = {}
    return w


def test_an_empty_family_moves_the_agent_to_the_next_with_work():
    w = _bare_worker({worker.TEXT: [{"job_id": 1, "task": "text"}]})
    assert w._lease_next() == [{"job_id": 1, "task": "text"}]
    assert w._family == worker.TEXT
    assert w._asked == [worker.PICTURES, worker.NAMES, worker.TEXT]


def test_entering_text_unloads_the_loaded_family_first(monkeypatch):
    w = _bare_worker({})
    w._loaded_family = worker.NAMES
    unloaded = []
    monkeypatch.setattr(w, "_unload_family", lambda f: unloaded.append(f) or True, raising=False)
    w._stopped = lambda evt: False
    assert w._enter_family(worker.TEXT, threading.Event())
    assert unloaded == [worker.NAMES]
    assert w._loaded_family == worker.TEXT
    assert w._fam_active[worker.TEXT] == 1


def test_entering_a_family_waits_while_another_has_jobs_in_flight():
    w = _bare_worker({})
    w._fam_active[worker.PICTURES] = 1
    stop = threading.Event()
    w._stopped = lambda evt: evt.is_set()
    stop.set()
    # Stopped while a picture job still runs: it never takes the card.
    assert not w._enter_family(worker.TEXT, stop)
    assert w._fam_active[worker.TEXT] == 0


def test_memory_pressure_with_one_consumer_releases_the_reader_at_most_every_so_often(monkeypatch):
    # With one consumer there is none to shed, so the text reader's memory
    # pools are what the agent gives back to keep the VRAM reserve free.
    w = _bare_worker({})
    w._loaded_family = worker.TEXT
    w._reader_released_at = None
    released = []
    monkeypatch.setattr(ocr, "loaded", lambda: True)
    monkeypatch.setattr(ocr, "unload", lambda: released.append(1) or True)
    assert w._release_reader_pools()
    assert not w._release_reader_pools()      # again within the window: no
    assert released == [1]
    w._reader_released_at -= worker.READER_RELEASE_MIN_SECONDS
    assert w._release_reader_pools()
    assert released == [1, 1]


def test_memory_pressure_leaves_other_families_models_alone(monkeypatch):
    w = _bare_worker({})
    w._loaded_family = worker.PICTURES
    w._reader_released_at = None
    monkeypatch.setattr(ocr, "loaded", lambda: True)
    monkeypatch.setattr(ocr, "unload", lambda: pytest.fail("the reader is not the loaded family"))
    assert not w._release_reader_pools()


def test_text_jobs_are_their_own_family():
    assert worker.FAMILY_OF_TASK["text"] == worker.TEXT
    assert "text" in worker.OPT_IN_TASKS


def test_a_card_that_cannot_fit_text_skips_text_jobs_and_says_why(monkeypatch):
    asked = []

    def lease(batch, tasks, family=None):
        asked.append((family, tasks))
        return []

    w = worker.Worker.__new__(worker.Worker)
    w.client = type("C", (), {"lease": staticmethod(lease)})()
    w.cfg = type("Cfg", (), {"batch_size": 4})()
    w._family = worker.TEXT
    w._pictures_checked = 0.0
    w._skipped = {}
    w._skip_until = {}
    w._failure_run = {}
    monkeypatch.setattr(worker.gpumem, "GUARD", {})

    w._skip_family(worker.TEXT, "too big for this card")
    assert w._lease_next() == []
    assert all(family != worker.TEXT for family, _ in asked)
    assert all("text" not in tasks and "text_ja" not in tasks for _, tasks in asked)
    why = worker.gpumem.summary()["skipped"][worker.TEXT]
    assert why.startswith("too big for this card; trying again at ")


def test_a_session_that_reached_its_own_memory_limit_counts_as_out_of_memory():
    # onnxruntime's wording when a capped session's arena is full.
    exc = RuntimeError(
        "Non-zero status code returned while running Concat node. "
        "Available memory of 38973952 is smaller than requested bytes of 251920384"
    )
    assert ocr.out_of_memory(exc)
    assert not ocr.out_of_memory(RuntimeError("cannot identify image file"))


def test_a_skipped_family_is_tried_again_when_its_time_is_up(monkeypatch):
    w = _bare_worker({})
    monkeypatch.setattr(worker.gpumem, "GUARD", {})
    now = [1000.0]
    monkeypatch.setattr(worker.time, "monotonic", lambda: now[0])
    w._skip_family(worker.TEXT, "too big")
    assert w._is_skipped(worker.TEXT)
    assert "text" not in w._lease_tasks()
    now[0] += worker.SKIP_RETRY_SECONDS
    assert not w._is_skipped(worker.TEXT)
    assert "text" in w._lease_tasks()
    assert worker.gpumem.summary()["skipped"] == {}


def test_a_family_whose_jobs_keep_failing_is_skipped_with_the_error(monkeypatch):
    w = _bare_worker({})
    monkeypatch.setattr(worker.gpumem, "GUARD", {})
    for _ in range(worker.FAILURE_RUN_LIMIT - 1):
        w._job_failed(worker.TEXT, RuntimeError("model broke"))
    assert not w._is_skipped(worker.TEXT)
    # A job that works breaks the run.
    w._job_done(worker.TEXT)
    for _ in range(worker.FAILURE_RUN_LIMIT - 1):
        w._job_failed(worker.TEXT, RuntimeError("model broke"))
    assert not w._is_skipped(worker.TEXT)
    w._job_failed(worker.TEXT, RuntimeError("model broke"))
    assert w._is_skipped(worker.TEXT)
    assert "jobs in a row failed: model broke" in w._skipped[worker.TEXT]
    # Other families keep going.
    assert not w._is_skipped(worker.PICTURES)
