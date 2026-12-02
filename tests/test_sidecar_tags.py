"""Reading tags out of sidecars (utils/sidecar_tags.py): a post record's
`tags` in its three shapes, and a Hydrus export's .txt and .json sidecars."""

import json

from backend.app.models.sidecar_tag import MAX_SIDECAR_TAG
from backend.app.utils.sidecar_tags import (
    clean_tags,
    hydrus_tags,
    is_hydrus_json,
    is_hydrus_txt,
    post_tags,
)


def test_clean_tags_trims_collapses_caps_and_dedupes_ignoring_case():
    long = "x" * (MAX_SIDECAR_TAG + 10)
    assert clean_tags(["  Blue  sky ", "blue sky", "", 7, None, long]) == [
        "Blue sky", "x" * MAX_SIDECAR_TAG,
    ]


def test_post_tags_reads_a_list_a_string_and_a_category_dict():
    assert post_tags({"tags": ["2026", "CG"]}) == ["2026", "CG"]
    assert post_tags({"tags": "blue_sky cat"}) == ["blue_sky", "cat"]
    assert post_tags({"tags": {"general": ["cat"], "character": ["alice"]}}) == [
        "cat", "character:alice",
    ]
    assert post_tags({"title": "no tags"}) == []
    assert post_tags(None) == []


def test_hydrus_txt_is_one_tag_per_line(tmp_path):
    pic = tmp_path / "a.jpg"
    pic.write_bytes(b"x")
    (tmp_path / "a.jpg.txt").write_text("character:alice\n\nseries:wonderland\nblue sky\n")
    assert hydrus_tags(pic) == ["character:alice", "series:wonderland", "blue sky"]
    assert is_hydrus_txt(tmp_path / "a.jpg.txt")
    (tmp_path / "readme.txt").write_text("hello")
    assert not is_hydrus_txt(tmp_path / "readme.txt")


def test_hydrus_json_is_a_list_or_a_tags_object_never_a_post_record(tmp_path):
    pic = tmp_path / "b.png"
    pic.write_bytes(b"x")
    side = tmp_path / "b.png.json"
    side.write_text(json.dumps(["creator:bob", "cat"]))
    assert hydrus_tags(pic) == ["creator:bob", "cat"]
    side.write_text(json.dumps({"tags": ["cat"]}))
    assert hydrus_tags(pic) == ["cat"]
    side.write_text(json.dumps({"category": "patreon", "tags": ["2026"]}))
    assert hydrus_tags(pic) is None
    assert not is_hydrus_json({"category": "patreon", "tags": ["2026"]})


def test_no_hydrus_sidecar_is_none_and_an_empty_one_is_empty(tmp_path):
    pic = tmp_path / "c.jpg"
    pic.write_bytes(b"x")
    assert hydrus_tags(pic) is None
    (tmp_path / "c.jpg.txt").write_text("\n")
    assert hydrus_tags(pic) == []


def test_split_namespace_maps_known_prefixes_and_skips_the_artist():
    from backend.app.utils.sidecar_tags import split_namespace

    assert split_namespace("character:alice_liddell") == ("character", "alice liddell")
    assert split_namespace("series:Wonderland") == ("fandom", "Wonderland")
    assert split_namespace("Blue  sky") == (None, "Blue sky")
    # A prefix that is not a namespace is part of the name.
    assert split_namespace("re:zero") == (None, "re:zero")
    assert split_namespace("creator:bob") is None
    assert split_namespace("page:3") is None
    assert split_namespace("character:") is None
