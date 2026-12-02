import zipfile
from pathlib import Path

import pytest

from backend.app.services.archive_extractor import extract_archive, is_archive


def test_is_archive():
    assert is_archive(Path("a.zip"))
    assert is_archive(Path("a.CBZ"))
    assert is_archive(Path("a.rar"))
    assert is_archive(Path("a.7z"))
    assert not is_archive(Path("a.jpg"))


def _zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_zip_members_enumerated(tmp_path):
    z = tmp_path / "set.zip"
    _zip(z, {"a.jpg": b"img", "sub/b.png": b"img2", "notes.txt": b"hi"})
    with extract_archive(z) as members:
        names = sorted(n for n, _ in members)
        assert names == ["a.jpg", "notes.txt", "sub/b.png"]
        for _, p in members:
            assert p.is_file()
    for _, p in members:
        assert not p.exists()  # temp cleaned on exit


def test_cbz_alias(tmp_path):
    z = tmp_path / "set.cbz"
    _zip(z, {"p1.jpg": b"i"})
    with extract_archive(z) as members:
        assert [n for n, _ in members] == ["p1.jpg"]


def test_misnamed_zip_detected_and_extracted(tmp_path):
    """A real zip whose filename has no usable extension (Patreon attachment
    URL-blob name) is detected by magic bytes and its members extracted —
    previously it was filed as an opaque attachment and never opened."""
    z = tmp_path / "01_https___www.patreon.com_media-u_v3_131083093"
    _zip(z, {"a.jpg": b"img", "b.png": b"img2"})
    assert is_archive(z)
    with extract_archive(z) as members:
        assert sorted(n for n, _ in members) == ["a.jpg", "b.png"]


def test_non_archive_with_dotted_name_is_not_archive(tmp_path):
    """A non-archive file with a dotted/extension-less name isn't misdetected."""
    f = tmp_path / "01_https___www.patreon.com_media-u_v3_999"
    f.write_bytes(b"\x89PNG\r\n\x1a\n not really but not a zip")
    assert not is_archive(f)


def test_corrupt_archive_yields_nothing(tmp_path):
    bad = tmp_path / "broken.zip"
    bad.write_bytes(b"not a zip at all")
    with extract_archive(bad) as members:
        assert members == []


def test_a_damaged_member_costs_only_itself(tmp_path):
    """One member whose bytes no longer match its CRC stops extractall part
    way. The members before AND after it still come out; the damaged one,
    written out in full but wrong, is left out."""
    z = tmp_path / "set.zip"
    with zipfile.ZipFile(z, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.jpg", b"A" * 64)
        zf.writestr("b.jpg", b"B" * 64)
        zf.writestr("c.jpg", b"C" * 64)
    raw = z.read_bytes()
    assert raw.count(b"B" * 64) == 1
    z.write_bytes(raw.replace(b"B" * 64, b"B" * 63 + b"X"))
    with extract_archive(z) as members:
        assert [n for n, _ in members] == ["a.jpg", "c.jpg"]
        assert [p.read_bytes() for _, p in members] == [b"A" * 64, b"C" * 64]


def test_a_zip_cut_off_before_its_directory_yields_nothing(tmp_path):
    """A zip keeps its directory at the end, so one cut off part-way (a
    download that ended early) can't even be listed: there is nothing to
    check members against, and the result is empty rather than an error."""
    z = tmp_path / "set.zip"
    with zipfile.ZipFile(z, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.jpg", b"A" * 64)
        zf.writestr("b.jpg", b"B" * 64)
    z.write_bytes(z.read_bytes()[:100])
    with extract_archive(z) as members:
        assert members == []


def test_newest_member_time_skips_clock_errors(tmp_path):
    """The newest real member time; zip's 1980 zero date and a time in the
    future are clocks that were never set, not dates."""
    from datetime import UTC, datetime

    from backend.app.services.archive_extractor import newest_member_time

    z = tmp_path / "set.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(zipfile.ZipInfo("a.jpg", date_time=(2019, 5, 1, 8, 0, 0)), b"a")
        zf.writestr(zipfile.ZipInfo("b.jpg", date_time=(2019, 5, 6, 12, 30, 0)), b"b")
        zf.writestr(zipfile.ZipInfo("c.txt", date_time=(1980, 1, 1, 0, 0, 0)), b"c")
        zf.writestr(zipfile.ZipInfo("d.txt", date_time=(2099, 1, 1, 0, 0, 0)), b"d")
    assert newest_member_time(z) == datetime(2019, 5, 6, 12, 30, tzinfo=UTC)

    bare = tmp_path / "bare.zip"
    with zipfile.ZipFile(bare, "w") as zf:
        zf.writestr(zipfile.ZipInfo("c.txt", date_time=(1980, 1, 1, 0, 0, 0)), b"c")
    assert newest_member_time(bare) is None
    assert newest_member_time(tmp_path / "missing.zip") is None


def test_7z_roundtrip(tmp_path):
    py7zr = pytest.importorskip("py7zr")
    a = tmp_path / "s.7z"
    (tmp_path / "x.jpg").write_bytes(b"img")
    with py7zr.SevenZipFile(a, "w") as zf:
        zf.write(tmp_path / "x.jpg", "x.jpg")
    with extract_archive(a) as members:
        assert [n for n, _ in members] == ["x.jpg"]


def test_rar_corrupt_is_failsoft(tmp_path):
    pytest.importorskip("rarfile")
    bad = tmp_path / "b.rar"
    bad.write_bytes(b"Rar! not really")
    with extract_archive(bad) as members:
        assert members == []  # invalid / no unrar → fail-soft, nothing lost


def test_a_lone_later_volume_of_a_split_rar_opens_on_its_own(tmp_path, monkeypatch):
    """Its first volume isn't beside it, so rarfile refuses it unless it reads
    that volume alone; the files wholly inside it are then readable."""
    import rarfile

    from backend.app.services.archive_extractor import open_rar

    calls = []

    class _Rar:
        def __init__(self, path, part_only=False):
            calls.append(part_only)
            if not part_only:
                raise rarfile.NeedFirstVolume("Need to start from first volume", 1)

    monkeypatch.setattr(rarfile, "RarFile", _Rar)
    assert isinstance(open_rar(tmp_path / "pack.part2.rar"), _Rar)
    assert calls == [False, True]
