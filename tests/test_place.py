"""place_file and can_link: how a file reaches the library."""

import os

from backend.app.utils.place import can_link, place_file


def _refuse_links(monkeypatch):
    def refuse(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", refuse)


def test_place_links_on_one_filesystem(tmp_path):
    src = tmp_path / "handoff" / "a.jpg"
    src.parent.mkdir()
    src.write_bytes(b"jpeg")
    dest = tmp_path / "library" / "artist" / "a.jpg"

    assert place_file(src, dest) == "linked"
    assert dest.samefile(src)
    assert src.stat().st_nlink == 2


def test_place_copies_when_the_link_is_refused(tmp_path, monkeypatch):
    _refuse_links(monkeypatch)
    src = tmp_path / "a.jpg"
    src.write_bytes(b"jpeg")
    dest = tmp_path / "library" / "a.jpg"

    assert place_file(src, dest) == "copied"
    assert dest.read_bytes() == b"jpeg"
    assert not dest.samefile(src)


def test_place_replaces_an_existing_destination_and_leaves_no_temp_name(tmp_path):
    src = tmp_path / "new.jpg"
    src.write_bytes(b"new")
    dest = tmp_path / "library" / "a.jpg"
    dest.parent.mkdir()
    dest.write_bytes(b"old")

    place_file(src, dest)

    assert dest.read_bytes() == b"new"
    assert sorted(p.name for p in dest.parent.iterdir()) == ["a.jpg"]


def test_can_link_tries_a_real_link_and_cleans_up(tmp_path):
    source_dir = tmp_path / "handoff"
    (source_dir / "artist").mkdir(parents=True)
    (source_dir / "artist" / "a.jpg").write_bytes(b"x")
    library = tmp_path / "library"

    assert can_link(source_dir, library) is True
    assert list(library.iterdir()) == []
    assert (source_dir / "artist" / "a.jpg").stat().st_nlink == 1


def test_can_link_reports_a_refused_link(tmp_path, monkeypatch):
    _refuse_links(monkeypatch)
    source_dir = tmp_path / "handoff"
    source_dir.mkdir()
    (source_dir / "a.jpg").write_bytes(b"x")

    assert can_link(source_dir, tmp_path / "library") is False


def test_can_link_is_unknown_for_an_empty_folder(tmp_path):
    source_dir = tmp_path / "handoff"
    (source_dir / ".hidden").mkdir(parents=True)
    (source_dir / ".a.jpg.1f2e.tmp").write_bytes(b"mid-write")

    assert can_link(source_dir, tmp_path / "library") is None
