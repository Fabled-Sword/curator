"""manga-ocr, for the 'text_ja' task: re-reads each line PP-OCRv5 found on a
page the translation service named Japanese.

manga-ocr (kha-white/manga-ocr-base) reads one cropped line of Japanese comic
lettering at a time, vertical or horizontal, and reads it more truly than
PP-OCRv5 (ユバァ where PP-OCRv5 read ュバ). It has no detector, so it reads the
boxes Curator sends with the job (PP-OCRv5's) and cannot find a line PP-OCRv5
missed. It gives no confidence, so its lines carry no score.

Model: about 450 MB, downloaded from Hugging Face into HF_HOME the first time
a text_ja job runs, so a restart does not fetch it again. On the GPU it takes
about 0.8 GB, beside PP-OCRv5's reader in the text family (see worker.TEXT);
on the bench it read a page's lines in about 0.2 s.

⚠️ The manga-ocr names used here (MangaOcr, its pretrained_model_name_or_path
and force_cpu arguments, calling it with a PIL image, and its `model`
attribute) can drift between releases. They are checked against manga-ocr
0.1.14.
"""
import logging
import threading
import time

from . import accel
from .ocr import NotOnGpu

log = logging.getLogger("fc_agent.manga")

READER = "manga-ocr"
MODEL_ID = "kha-white/manga-ocr-base"

# Pixels added around each box before it is read. PP-OCRv5's boxes sit tight
# on the strokes, and manga-ocr misreads a character whose edge is cut off.
PAD_PX = 4
# A box smaller than this on either side holds no readable character.
MIN_SIDE_PX = 6

_reader = None
_model = ""
_lock = threading.Lock()
_run_lock = threading.Lock()


def _load():
    """Build manga-ocr on the GPU. Its constructor downloads the model on first
    use and reads a sample picture once to warm up."""
    from manga_ocr import MangaOcr

    try:
        from importlib.metadata import version
        ver = version("manga-ocr")
    except Exception:   # noqa: BLE001 — the version is only a label
        ver = "?"
    return MangaOcr(pretrained_model_name_or_path=MODEL_ID, force_cpu=False), (
        f"{MODEL_ID} · manga-ocr {ver}"
    )


def _check_gpu(reader) -> None:
    """Record manga-ocr's device in the agent's accel report (as "manga",
    beside "ocr") and raise NotOnGpu when it is not on the GPU."""
    try:
        device = str(reader.model.device)
    except Exception as exc:   # noqa: BLE001 — a renamed attribute reads as unknown
        device = f"unknown ({type(exc).__name__})"
    if not device.startswith("cuda"):
        reason = f"manga-ocr not on the GPU: {device}"
        accel.LAST["manga"] = {"device": "cpu", "error": reason}
        log.warning(reason)
        raise NotOnGpu(reason)
    accel.LAST["manga"] = {"device": "cuda"}


def crop_box(box, width: int, height: int) -> tuple[int, int, int, int] | None:
    """A line's four corners as fractions of the picture → the pixel
    rectangle around them, padded by PAD_PX and kept inside the picture, as
    (left, top, right, bottom). None when it is too small to hold a character."""
    try:
        xs = [float(x) * width for x, _ in box]
        ys = [float(y) * height for _, y in box]
    except (TypeError, ValueError):
        return None
    left = max(0, int(min(xs)) - PAD_PX)
    top = max(0, int(min(ys)) - PAD_PX)
    right = min(width, int(max(xs) + 0.999) + PAD_PX)
    bottom = min(height, int(max(ys) + 0.999) + PAD_PX)
    if right - left < MIN_SIDE_PX or bottom - top < MIN_SIDE_PX:
        return None
    return left, top, right, bottom


def read(image, boxes: list) -> tuple[str, list[dict], float]:
    """Read each box of a PIL image with manga-ocr. Returns (model, lines,
    seconds), each line {text, box} with the box as sent; a box read as
    nothing is left out. The first call downloads and loads the model and
    checks it is on the GPU; ocr.NotOnGpu is raised when it is not, as for
    PP-OCRv5, since on the CPU it reads many times slower."""
    global _reader, _model
    with _lock:
        if _reader is None:
            reader, model = _load()
            try:
                _check_gpu(reader)
            except NotOnGpu:
                del reader
                raise
            _reader, _model = reader, model
        reader, model = _reader, _model
    page = image.convert("RGB")
    lines = []
    # One page at a time, as in ocr.py: the jobs share this one model.
    with _run_lock:
        started = time.perf_counter()
        for box in boxes:
            rect = crop_box(box, page.width, page.height)
            if rect is None:
                continue
            text = str(reader(page.crop(rect)) or "").strip()
            if text:
                lines.append({"text": text, "box": box})
        seconds = time.perf_counter() - started
    return model, lines, seconds


def loaded() -> bool:
    return _reader is not None


def unload() -> bool:
    """Drop the model so its GPU memory can be reclaimed; the next text_ja
    job loads it again. True when it was loaded."""
    global _reader
    with _lock:
        had = _reader is not None
        _reader = None
    if had:
        import gc

        gc.collect()
    return had
