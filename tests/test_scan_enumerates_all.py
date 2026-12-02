"""Scan no longer filters to media-only."""

import pytest

pytestmark = pytest.mark.integration


def test_scan_includes_non_media(tmp_path):
    from backend.app.tasks import scan as scan_mod

    root = tmp_path / "imp"
    (root / "Alice").mkdir(parents=True)
    (root / "Alice" / "pic.jpg").write_bytes(b"x")
    (root / "Alice" / "pack.zip").write_bytes(b"x")
    (root / "Alice" / "doc.pdf").write_bytes(b"x")
    (root / "Alice" / "meta.json").write_text("{}")
    (root / "Alice" / "pic.jpg.json").write_text("{}")
    (root / "Alice" / "_post.json").write_text("{}")
    (root / "Alice" / "20261101_123_post.json").write_text("{}")
    (root / "Alice" / ".hidden").write_text("x")
    (root / "Alice" / "pic.jpg.txt").write_text("character:alice\n")
    (root / "Alice" / "notes.txt").write_text("a readme")

    seen = sorted(p.name for p in scan_mod._iter_import_files(root))
    # A file's sidecar (JSON, or a Hydrus tag .txt) and dotfiles are left out;
    # a post's own record and a plain .txt are in.
    assert seen == [
        "20261101_123_post.json", "_post.json", "doc.pdf", "notes.txt", "pack.zip", "pic.jpg",
    ]
