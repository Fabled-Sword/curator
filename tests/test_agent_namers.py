"""The agent's name guesses: which tagger outputs are kept, how a series gets
its score, and which crops each model runs on. The taggers themselves need a
GPU build, so their calls are replaced here."""
from agent.fc_agent import namers


def test_shape_keeps_the_strongest_characters_above_the_floor():
    rows = namers.shape(
        "m", {"a": 0.9, "b": 0.1, "c": 0.5, "d": 0.3},
        floor=0.2, per_crop=2,
    )
    assert [(r["name"], r["category"]) for r in rows] == [
        ("a", "character"), ("c", "character"),
    ]


def test_a_series_scores_as_its_strongest_kept_character():
    rows = namers.shape(
        "m", {"hu_tao": 0.9, "boo_tao": 0.6, "faint": 0.1},
        {"hu_tao": ["genshin_impact"], "boo_tao": ["genshin_impact"],
         "faint": ["other_show"]},
        floor=0.2,
    )
    series = [(r["name"], r["score"]) for r in rows if r["category"] == "copyright"]
    assert series == [("genshin_impact", 0.9)]


def test_guess_runs_each_known_model_on_the_picture_and_each_readable_figure(monkeypatch):
    calls = []

    def fake_run(model, image):
        calls.append((model, image))
        return [{"model": model, "name": f"seen_{image}", "category": "character",
                 "score": 0.8}]

    def crop(image, bbox, pad):
        return None if bbox[2] < 0.05 else f"crop{bbox[0]}"

    monkeypatch.setattr(namers, "_run", fake_run)
    ran, rows = namers.guess(
        "whole",
        [{"region_id": 7, "bbox": [0.1, 0.0, 0.5, 0.5]},
         {"region_id": 8, "bbox": [0.9, 0.0, 0.01, 0.01]}],
        [namers.PIXAI, "not-in-this-build"],
        crop,
    )
    assert ran == [namers.PIXAI]
    assert calls == [(namers.PIXAI, "whole"), (namers.PIXAI, "crop0.1")]
    assert [(r["region_id"], r["bbox"], r["name"]) for r in rows] == [
        (None, None, "seen_whole"),
        (7, [0.1, 0.0, 0.5, 0.5], "seen_crop0.1"),
    ]
