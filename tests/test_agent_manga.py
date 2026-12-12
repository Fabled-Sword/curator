"""The agent's Japanese re-reader: each box Curator sent is cropped from the
page with a little room around it and read; a reader that loaded on the CPU
fails the job; and text_ja jobs run in the text family. manga-ocr itself
needs the GPU build, so it is replaced here."""
import pytest
from PIL import Image

from agent.fc_agent import accel, manga, ocr, worker

BOX = [[0.1, 0.2], [0.3, 0.2], [0.3, 0.4], [0.1, 0.4]]


class _Reader:
    """Stands in for MangaOcr: answers with the size of the crop it was given."""

    def __init__(self, device="cuda:0"):
        self.model = type("Model", (), {"device": device})()
        self.crops = []

    def __call__(self, image):
        self.crops.append(image.size)
        return f"{image.size[0]}x{image.size[1]}"


@pytest.fixture(autouse=True)
def _fresh_reader(monkeypatch):
    monkeypatch.setattr(manga, "_reader", None)
    monkeypatch.setattr(manga, "_model", "")
    monkeypatch.setattr(accel, "LAST", {})


def test_a_box_is_cropped_with_room_around_it():
    # 200x100 page: the box spans x 20-60, y 20-40, padded by PAD_PX.
    pad = manga.PAD_PX
    assert manga.crop_box(BOX, 200, 100) == (20 - pad, 20 - pad, 60 + pad, 40 + pad)


def test_a_box_at_the_edge_stays_inside_the_page():
    edge = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    assert manga.crop_box(edge, 200, 100) == (0, 0, 200, 100)


def test_a_box_too_small_or_malformed_is_skipped():
    tiny = [[0.5, 0.5], [0.5, 0.5], [0.5, 0.5], [0.5, 0.5]]
    assert manga.crop_box(tiny, 2, 2) is None
    assert manga.crop_box([["a", 0]] * 4, 200, 100) is None


def test_each_box_is_read_and_returned_with_its_box(monkeypatch):
    reader = _Reader()
    monkeypatch.setattr(manga, "_load", lambda: (reader, "manga-ocr test"))
    model, lines, seconds = manga.read(Image.new("RGB", (200, 100)), [BOX, BOX])
    assert model == "manga-ocr test"
    assert [line["box"] for line in lines] == [BOX, BOX]
    assert "score" not in lines[0], "manga-ocr gives no confidence"
    assert seconds >= 0
    assert accel.LAST["manga"] == {"device": "cuda"}
    assert manga.loaded()


def test_a_reader_on_the_cpu_fails_and_stays_unloaded(monkeypatch):
    monkeypatch.setattr(manga, "_load", lambda: (_Reader("cpu"), "m"))
    with pytest.raises(ocr.NotOnGpu):
        manga.read(Image.new("RGB", (200, 100)), [BOX])
    assert accel.LAST["manga"]["device"] == "cpu"
    assert not manga.loaded()


def test_text_ja_jobs_run_in_the_text_family():
    assert worker.FAMILY_OF_TASK["text_ja"] == worker.TEXT
    assert "text_ja" in worker.OPT_IN_TASKS
