import os
from pathlib import Path

from backend.app.services.attachment_store import AttachmentStore


def test_store_layout_and_dedup(tmp_path):
    src = tmp_path / "pack.zip"
    src.write_bytes(b"\x00\x01binary\xff")
    store = AttachmentStore(content_root=tmp_path / "images")
    sha = "ab" + "c" * 62

    p1, placed = store.store(src, sha)
    assert p1.endswith(f"attachments/{sha[:3]}/{sha}.zip")
    assert Path(p1).read_bytes() == b"\x00\x01binary\xff"
    assert placed == "linked"

    # second store of same sha: returns same path, no rewrite, nothing placed
    before = Path(p1).stat().st_mtime_ns
    p2, placed_again = store.store(src, sha)
    assert p2 == p1
    assert placed_again is None
    assert Path(p1).stat().st_mtime_ns == before


def test_store_links_so_the_source_and_the_store_share_one_copy(tmp_path):
    src = tmp_path / "handoff" / "build.zip"
    src.parent.mkdir()
    src.write_bytes(b"PK\x03\x04")
    store = AttachmentStore(content_root=tmp_path / "images")

    stored, _ = store.store(src, "d" * 64)

    assert os.path.samefile(stored, src)
    assert src.stat().st_nlink == 2
    assert src.read_bytes() == b"PK\x03\x04"


def test_store_copies_when_the_link_is_refused(tmp_path, monkeypatch):
    def refuse(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", refuse)
    src = tmp_path / "pack.zip"
    src.write_bytes(b"bytes")
    store = AttachmentStore(content_root=tmp_path / "images")

    stored, placed = store.store(src, "e" * 64)

    assert placed == "copied"
    assert Path(stored).read_bytes() == b"bytes"
    assert src.stat().st_nlink == 1


def test_store_preserves_extension_case_insensitive(tmp_path):
    src = tmp_path / "Doc.PDF"
    src.write_bytes(b"%PDF-1.4")
    store = AttachmentStore(content_root=tmp_path / "images")
    p, _ = store.store(src, "f" * 64)
    assert p.endswith(".pdf")


def test_copy_fallback_keeps_the_modification_time(tmp_path, monkeypatch):
    """A copied file keeps the source's modification time, which the
    library's date fallbacks read."""
    def refuse(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", refuse)
    src = tmp_path / "a.bin"
    src.write_bytes(b"x")
    os.utime(src, (1_000_000_000, 1_000_000_000))
    store = AttachmentStore(content_root=tmp_path / "images")

    stored, _ = store.store(src, "1" * 64)

    assert Path(stored).stat().st_mtime == src.stat().st_mtime
