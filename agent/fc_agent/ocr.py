"""The text reader, for the 'text' task: PP-OCRv5 through RapidOCR finds each
line of text in a still picture and reads it.

One PP-OCRv5 model reads Chinese, Japanese, English and other Latin-script
text, so every picture gets this reader whatever its language. The server
keeps the lines with their boxes; deciding a picture's language is
Interpreter's job, not this reader's.

Models: the PP-OCRv5 *server* text detector and recogniser, plus RapidOCR's
small text-line orientation classifier. RapidOCR downloads them from
ModelScope the first time a text job runs, checks each against its SHA-256,
and keeps them under MODEL_DIR on the agent's model volume, so a restart does
not fetch them again. The server models were measured against the smaller
"mobile" ones on comic pages from a real library: the mobile ones misread
more Japanese and picked up more stray marks.

GPU memory: about 6 GB on a 12 GB card while loaded, which is why text jobs
are their own family in the worker (see worker.TEXT) and never share the card
with the picture or name models. RapidOCR shrinks a page whose longest side
is over READ_SIDE (2000 px) before it finds and reads the lines, so a page
larger than that is read in overlapping tiles of at most READ_SIDE a side
instead, at its full resolution (see pieces()). A smaller reading size
(1280 px) saved 2 GB but lost lines.

⚠️ The RapidOCR names used here (the params keys, LangDet/LangRec/ModelType/
OCRVersion, the result's boxes/txts/scores, and text_det/text_rec.session.
session for the provider check) can drift between RapidOCR releases. They are
checked against RapidOCR 3.10.
"""
import logging
import os
import threading
import time

from . import accel, gpumem

log = logging.getLogger("fc_agent.ocr")

# Where RapidOCR keeps the downloaded models: beside the other models, on the
# volume HF_HOME points at, instead of inside the installed package where a
# new container would start without them.
MODEL_DIR = os.path.join(os.environ.get("HF_HOME", "/models"), "rapidocr")

READER = "ppocr"

_engine = None
_model = ""
# The reader's models whose device is checked, and those of the loaded reader
# not checked yet: RapidOCR builds each only when a call first needs it.
_PARTS = ("text_det", "text_rec")
_unchecked: set[str] = set()
_lock = threading.Lock()
# One page at a time through the reader. The worker runs several jobs at once,
# and they share this one engine: read together, large pages multiply the GPU
# memory past what one reading takes, and the extra reads fail.
_run_lock = threading.Lock()

# The largest side RapidOCR reads at: it shrinks a bigger page to this before
# finding and reading lines, losing small lettering (a 1000×6000 page would be
# read at a third of its size). A page with a side over this is read in tiles.
# Passed to RapidOCR as its max_side_len, so the two cannot drift apart.
READ_SIDE = 2000
# How far neighbouring tiles overlap: half a tile (1000 px for READ_SIDE
# tiles). A line up to this long that a tile's edge cuts through lies whole
# inside its neighbour, and is kept from there.
PIECE_OVERLAP = READ_SIDE // 2
# On a card that cannot spare the memory for READ_SIDE tiles, the reader
# shrinks its tiles by SHRINK each time a page runs out of memory on a freshly
# loaded reader, down to MIN_READ_SIDE (the size the detector scales a smaller
# picture up to anyway). The page is still read at full resolution, in more
# pieces; only the longest line read whole gets shorter.
SHRINK = 0.7
MIN_READ_SIDE = 736
# RapidOCR's detector scales a picture whose short side is under this up until
# it is this long (its Det.limit_side_len, with limit_type "min"), whatever
# its long side: a 40×2000 picture is found in at 736×36800.
DETECT_MIN_SIDE = 736
_read_side = READ_SIDE
# A reader loaded with at least this much GPU memory to spare goes back to
# READ_SIDE tiles; one full tile takes well under it.
FULL_TILE_BUDGET_MB = 3072
# How far around each line the glance finds (in the page's pixels) a tile
# still counts as touching it: a line's box found on the shrunk page can be a
# few pixels smaller than the same line found at full size.
GLANCE_MARGIN = 32
# RapidOCR keeps the use_det/use_cls/use_rec flags of a call on the engine
# for every call after it, so each call names all three: a read after the
# glance (detector only) would otherwise find lines and read none of them.
_READ = {"use_det": True, "use_cls": True, "use_rec": True}
_DETECT_ONLY = {"use_det": True, "use_cls": False, "use_rec": False}



def gpu_memory_params() -> dict:
    """RapidOCR params for the reader's onnxruntime sessions (detector,
    orientation classifier, recogniser: each its own memory pool): memory
    taken only as each page needs it, and capped at what the card can spare
    now (gpumem.cuda_options)."""
    return {
        f"EngineConfig.onnxruntime.cuda_ep_cfg.{key}": value
        for key, value in gpumem.cuda_options().items()
    }


class _QuietEmpty(logging.Filter):
    """Drops RapidOCR's warning for a picture with no text in it, which most
    pictures are, so the agent's log keeps the lines that say something."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "text detection result is empty" not in record.getMessage()


class NotOnGpu(RuntimeError):
    """The text reader's models loaded on the CPU. onnxruntime falls back
    there without raising when its CUDA provider cannot start, and the reader
    is then about a hundred times slower, so the job fails with the reason
    instead of crawling through the library."""


class DoesNotFit(RuntimeError):
    """The text reader cannot read a page even in MIN_READ_SIDE tiles within
    the GPU memory this computer can spare. The worker stops taking text jobs
    and says why, rather than failing every page."""


def read_side() -> int:
    """The tile size the reader works at now (READ_SIDE, or smaller on a card
    that could not spare the memory for it)."""
    return _read_side


def _load():
    """Build the RapidOCR engine. onnxruntime-gpu reaches CUDA and cuDNN only
    once they are loaded; accel.report() at startup preloads them, and this
    repeats the preload so a reader built on its own is not left on the CPU."""
    import onnxruntime

    preload = getattr(onnxruntime, "preload_dlls", None)
    if preload is not None:
        preload()
    import rapidocr
    from rapidocr import LangDet, LangRec, ModelType, OCRVersion, RapidOCR

    rapid_log = logging.getLogger("RapidOCR")
    if not any(isinstance(f, _QuietEmpty) for f in rapid_log.filters):
        rapid_log.addFilter(_QuietEmpty())

    os.makedirs(MODEL_DIR, exist_ok=True)
    # The sessions are capped at what the card has free now; memory torch
    # holds cached for another family would otherwise count against them.
    gpumem.release_torch_cache()
    engine = RapidOCR(params={
        "Global.model_root_dir": MODEL_DIR,
        "Global.max_side_len": READ_SIDE,
        "Det.ocr_version": OCRVersion.PPOCRV5, "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Det.model_type": ModelType.SERVER, "Rec.model_type": ModelType.SERVER,
        "Det.lang_type": LangDet.CH, "Rec.lang_type": LangRec.CH,
        "EngineConfig.onnxruntime.use_cuda": True,
        **gpu_memory_params(),
    })
    version = getattr(rapidocr, "__version__", "?")
    return engine, f"PP-OCRv5 server det+rec · RapidOCR {version}"


def _full_tiles_if_room() -> None:
    """Before the reader is loaded for a new page: with room for full tiles
    again, go back to READ_SIDE, so a smaller size chosen under pressure
    earlier is not kept for good.

    Never on the reload that retries a page that ran out of memory: it would
    undo the smaller size that reload is about to try, the page would run out
    at READ_SIDE again, and the reader would load and run out about once a
    second for as long as the card had room for full tiles."""
    global _read_side
    gpumem.release_torch_cache()
    budget = gpumem.budget_mb()
    if budget is None or budget >= FULL_TILE_BUDGET_MB:
        _read_side = READ_SIDE


def _providers(engine, parts) -> dict:
    """The onnxruntime provider each of the given models of the reader runs
    on, for those built so far. RapidOCR builds each model on the first call
    that needs it: the recogniser waits for a page with a line to read, so
    after a page with no text (or a glance that found none) it is not there
    yet, and is left out rather than read as off the GPU. An attribute that
    is missing altogether (renamed in a RapidOCR release) reads as unknown."""
    found = {}
    for part in parts:
        if hasattr(engine, part) and getattr(engine, part) is None:
            continue
        try:
            found[part] = getattr(engine, part).session.session.get_providers()[0]
        except Exception as exc:   # noqa: BLE001 — a renamed attribute reads as unknown
            found[part] = f"unknown ({type(exc).__name__})"
    return found


def _check_gpu(engine) -> None:
    """Record the reader's device in the agent's accel report (as "ocr",
    beside torch and onnxruntime, so Curator's System view shows a reader on
    the CPU), and raise NotOnGpu when it is not on the GPU. Called after each
    read until every model has been built and checked (see _providers)."""
    providers = _providers(engine, sorted(_unchecked))
    on_cpu = {k: v for k, v in providers.items() if v != "CUDAExecutionProvider"}
    if on_cpu:
        reason = f"text reader not on the GPU: {on_cpu}"
        accel.LAST["ocr"] = {"device": "cpu", "error": reason}
        log.warning(reason)
        raise NotOnGpu(reason)
    _unchecked.difference_update(providers)
    if providers:
        accel.LAST["ocr"] = {"device": "cuda"}


def boxes_as_fractions(
    boxes, width: int, height: int, left: int = 0, top: int = 0,
) -> list[list[list[float]]]:
    """Each line's four corners in pixels → [x, y] fractions of the picture,
    so the box places the line at any display size. `left` and `top` are where
    the piece the boxes were found in sits in the picture."""
    out = []
    for box in boxes:
        out.append([[(float(x) + left) / width, (float(y) + top) / height] for x, y in box])
    return out


def lines_from(result, width: int, height: int, left: int = 0, top: int = 0) -> list[dict]:
    """RapidOCR's result as [{text, score, box}], in the order it found them.
    For a piece of a picture, `left` and `top` place it, and the boxes come
    back as fractions of the whole picture."""
    boxes = getattr(result, "boxes", None)
    texts = getattr(result, "txts", None)
    scores = getattr(result, "scores", None)
    if boxes is None or not texts:
        return []
    fractions = boxes_as_fractions(
        [b.tolist() if hasattr(b, "tolist") else b for b in boxes], width, height, left, top,
    )
    return [
        {"text": str(t), "score": float(s), "box": box}
        for t, s, box in zip(texts, scores or [], fractions, strict=False)
        if str(t).strip()
    ]


def spans(length: int, side: int = READ_SIDE) -> list[tuple[int, int, float, float]]:
    """One side of a page cut for reading: [(start, end, keep_from, keep_to)].
    A side up to `side` is one span. A longer one is cut into spans of `side`
    that overlap by half of it, the last ending at the edge.
    Neighbours split their overlap down the middle, and a line belongs to the
    span whose keep stretch holds its centre: a line up to PIECE_OVERLAP long
    then lies whole inside that span, and is kept once."""
    if length <= side:
        return [(0, length, float("-inf"), float("inf"))]
    step = side - side // 2
    starts = [*range(0, length - side, step), length - side]
    cuts = [float("-inf")]
    cuts += [(starts[i + 1] + starts[i] + side) / 2 for i in range(len(starts) - 1)]
    cuts.append(float("inf"))
    return [(s, s + side, cuts[i], cuts[i + 1]) for i, s in enumerate(starts)]


Piece = tuple[tuple[int, int, int, int], tuple[float, float, float, float]]


def pieces(width: int, height: int, side: int = READ_SIDE) -> list[Piece]:
    """How a page is read so that no part of it is shrunk: whole when neither
    side is over `side`, otherwise as a grid of overlapping tiles of at most
    `side` a side, top to bottom and left to right. Each piece is (crop,
    keep): the crop as (left, top, right, bottom) pixels, and keep as
    (x_from, x_to, y_from, y_to), the region whose lines it keeps."""
    return [
        ((x0, y0, x1, y1), (kx0, kx1, ky0, ky1))
        for y0, y1, ky0, ky1 in spans(height, side)
        for x0, x1, kx0, kx1 in spans(width, side)
    ]


def out_of_memory(exc: BaseException) -> bool:
    """True when a read failed because the GPU had no room for it, as opposed
    to a fault in the page or the reader."""
    msg = str(exc)
    # onnxruntime words it two ways: "Failed to allocate memory" when the card
    # is full, and "Available memory of N is smaller than requested bytes of
    # M" when the session's own limit (gpumem.cuda_options) is reached.
    return ("Failed to allocate memory" in msg
            or "smaller than requested bytes" in msg
            or "out of memory" in msg.lower())


def _engine_now():
    """The loaded engine and its model name, loading it first when needed.
    The third value is True when this call loaded it."""
    global _engine, _model
    with _lock:
        fresh = _engine is None
        if fresh:
            _engine, _model = _load()
            _unchecked.update(_PARTS)
        return _engine, _model, fresh


def _can_glance(width: int, height: int) -> bool:
    """True when the page shrunk to READ_SIDE keeps a short side of at least
    DETECT_MIN_SIDE, so the detector glances at no more than a full tile. A
    page longer than that against its width (over about 2.7 to 1, a long
    strip) would be scaled back up by the detector: an 800×40000 strip,
    shrunk to 40×2000, is found in at 736×36800, nine times a full tile, which
    a card that reads full tiles cannot hold. Its text is also too small at
    that shrink for the glance to be trusted, so such a page is read in all
    its tiles."""
    return min(width, height) * READ_SIDE >= DETECT_MIN_SIDE * max(width, height)


def _glance(engine, page) -> tuple[list[tuple[float, float, float, float]], float]:
    """Where the detector alone finds lines on the whole page shrunk to fit
    READ_SIDE, without reading them. Returns ([(left, top, right, bottom)] in
    the page's own pixels, widened by GLANCE_MARGIN, and the seconds spent).

    One detector pass at that size costs what a page read before tiling did.
    Measured on big pages that a read at that size called empty, the
    full-size tiles found nothing but stray single characters in the art; and
    on pages with text, every real line is at least 9 px tall at that size,
    which the detector finds."""
    started = time.perf_counter()
    # Shrunk here rather than by RapidOCR, so the boxes come back in pixels
    # of a picture whose scale is known.
    scale = READ_SIDE / max(page.width, page.height)
    small = page.resize((max(1, round(page.width * scale)), max(1, round(page.height * scale))))
    result = engine(small, **_DETECT_ONLY)
    seconds = time.perf_counter() - started
    boxes = getattr(result, "boxes", None)
    if boxes is None:
        return [], seconds
    regions = []
    for box in boxes:
        corners = box.tolist() if hasattr(box, "tolist") else box
        xs = [float(x) / scale for x, _ in corners]
        ys = [float(y) / scale for _, y in corners]
        regions.append((min(xs) - GLANCE_MARGIN, min(ys) - GLANCE_MARGIN,
                        max(xs) + GLANCE_MARGIN, max(ys) + GLANCE_MARGIN))
    return regions, seconds


def _touches(crop: tuple[int, int, int, int], region: tuple[float, float, float, float]) -> bool:
    left, top, right, bottom = crop
    return region[2] > left and region[0] < right and region[3] > top and region[1] < bottom


def _read_page(engine, page, side: int = READ_SIDE) -> tuple[list[dict], float]:
    """Read a page whole, or a large one in tiles (see pieces()), and return
    its lines placed on the whole page, and the seconds spent reading.

    A page that needs tiles is first glanced at (_glance): with no line found
    it is not read, and otherwise only the tiles that touch a found line are
    read. The tile whose keep region holds a line's centre always touches
    it, so each line is still read whole and kept once. On a card reading in
    smaller tiles than READ_SIDE the glance is skipped: it needs the memory a
    full tile does, which that card does not have. So is it on a long strip
    (_can_glance)."""
    width, height = page.width, page.height
    lines: list[dict] = []
    seconds = 0.0
    cut = pieces(width, height, side)
    regions = None
    if len(cut) > 1 and side >= READ_SIDE and _can_glance(width, height):
        regions, seconds = _glance(engine, page)
        if not regions:
            return [], seconds
    for crop, (kx0, kx1, ky0, ky1) in cut:
        if regions is not None and not any(_touches(crop, r) for r in regions):
            continue
        part = page if crop == (0, 0, width, height) else page.crop(crop)
        started = time.perf_counter()
        result = engine(part, **_READ)
        seconds += time.perf_counter() - started
        for line in lines_from(result, width, height, crop[0], crop[1]):
            n = len(line["box"])
            cx = sum(x for x, _ in line["box"]) / n * width
            cy = sum(y for _, y in line["box"]) / n * height
            if kx0 <= cx < kx1 and ky0 <= cy < ky1:
                lines.append(line)
    return lines, seconds


def read(image) -> tuple[str, list[dict], float]:
    """Read the text in a PIL image. Returns (model, lines, seconds). The
    first call downloads and loads the models; each read checks that the
    models built so far are on the GPU, until all have been (_check_gpu), and
    NotOnGpu is raised when one is not.

    A page the GPU has no room for is read again with the reader loaded
    afresh (dropping the engine frees the memory its sessions hold). If it
    still does not fit, the reader reads in smaller tiles from then on, down
    to MIN_READ_SIDE, still at full resolution; DoesNotFit is raised when even
    those do not fit."""
    global _read_side
    page = image.convert("RGB")
    with _run_lock:
        if not loaded():
            _full_tiles_if_room()
        engine, model, _fresh = _engine_now()
        reloaded = False
        while True:
            try:
                lines, seconds = _read_page(engine, page, _read_side)
                break
            except Exception as exc:
                if not out_of_memory(exc):
                    raise
            # Out of the except block, so its traceback no longer holds the engine.
            engine = None
            unload()
            if reloaded:
                if _read_side <= MIN_READ_SIDE:
                    budget = gpumem.budget_mb()
                    spare = f" ({budget:.0f} MB)" if budget is not None else ""
                    raise DoesNotFit(
                        f"the text reader cannot read a page even in {MIN_READ_SIDE} px "
                        f"tiles within the GPU memory this computer can spare{spare}"
                    )
                _read_side = max(MIN_READ_SIDE, int(_read_side * SHRINK))
                log.warning("text reader out of GPU memory on a fresh reader; reading "
                            "in %d px tiles from now on", _read_side)
            else:
                log.warning("text reader out of GPU memory; reloading it to read the page again")
            reloaded = True
            engine, model, _fresh = _engine_now()
        if _unchecked:
            try:
                _check_gpu(engine)
            except NotOnGpu:
                unload()
                raise
    return model, lines, seconds


def loaded() -> bool:
    return _engine is not None


def unload() -> bool:
    """Drop the reader's onnxruntime sessions so their GPU memory can be
    reclaimed; the next text job loads them again. True when anything was
    loaded."""
    global _engine
    with _lock:
        had = _engine is not None
        _engine = None
    if had:
        import gc

        gc.collect()
    return had
