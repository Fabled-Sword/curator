"""Layer-3 subprocess-isolated probe tests.

The bomb-guard cap is exercised against `_run_probe` directly (in-process,
where a monkeypatch on the module constant takes effect) — the real probe
runs in a subprocess that re-imports the module, so a parent-process
monkeypatch wouldn't reach the spawned interpreter.
"""

import zipfile
from pathlib import Path

from backend.app.utils import safe_probe
from tests.doubles import mark_zip_encrypted


def _zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_probe_archive_valid_zip(tmp_path):
    z = tmp_path / "ok.zip"
    _zip(z, {"a.jpg": b"hello", "b.png": b"world"})
    res = safe_probe.probe_archive(z)
    assert res.ok is True
    assert res.crashed is False


def test_probe_archive_corrupt_zip_clean_rejection(tmp_path):
    z = tmp_path / "broken.zip"
    z.write_bytes(b"PK\x03\x04 not really a zip past here")
    res = safe_probe.probe_archive(z)
    assert res.ok is False
    # Corrupt-but-handled (zipfile raises BadZipFile in the child) — a
    # clean rejection, not a hard crash.
    assert res.crashed is False
    assert res.reason


def _damaged_zip(path):
    """A stored zip whose middle member no longer matches its CRC."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.jpg", b"A" * 64)
        zf.writestr("b.jpg", b"B" * 64)
        zf.writestr("c.jpg", b"C" * 64)
    path.write_bytes(path.read_bytes().replace(b"B" * 64, b"B" * 63 + b"X"))


def test_a_damaged_member_passes_the_archive_on_with_the_damage_named(tmp_path):
    """A readable archive with one bad member is not rejected: extraction keeps
    the members that come out whole, so the probe only says what is damaged."""
    z = tmp_path / "set.zip"
    _damaged_zip(z)
    status, detail = safe_probe._run_probe(str(z))
    assert status == "damaged"
    assert "b.jpg" in detail
    res = safe_probe.probe_archive(z)
    assert res.ok is True
    assert "b.jpg" in res.reason


def test_an_archive_whose_files_are_all_encrypted_is_locked_not_damaged(tmp_path):
    """Whole but unreadable without its password: kept as it is, and named for
    what it is rather than as damage."""
    z = tmp_path / "commercial.zip"
    _zip(z, {"a.jpg": b"A" * 64, "b.jpg": b"B" * 64})
    mark_zip_encrypted(z)
    assert safe_probe._run_probe(str(z)) == ("locked", "2 of 2 files are encrypted")
    res = safe_probe.probe_archive(z)
    assert (res.ok, res.locked, res.crashed) == (False, True, False)
    assert res.reason == "2 of 2 files are encrypted"


def test_an_archive_with_some_files_encrypted_goes_on_to_extract_the_rest(tmp_path):
    z = tmp_path / "mixed.zip"
    _zip(z, {"a.jpg": b"A" * 64, "b.jpg": b"B" * 64, "c.jpg": b"C" * 64})
    mark_zip_encrypted(z, {"b.jpg"})
    assert safe_probe._run_probe(str(z)) == (
        "damaged", "password-protected: 1 of 3 files are encrypted",
    )
    res = safe_probe.probe_archive(z)
    assert res.ok is True and res.locked is False


def test_an_archive_whose_file_list_is_encrypted_is_locked(tmp_path, monkeypatch):
    """rarfile and py7zr raise PasswordRequired before listing anything."""
    class PasswordRequired(Exception):
        pass

    def _refuses(_path):
        raise PasswordRequired("Archive has encrypted headers")
    monkeypatch.setattr(safe_probe, "_inspect_archive", _refuses)
    assert safe_probe._run_probe(str(tmp_path / "pack.rar")) == (
        "locked", "its file list is encrypted",
    )


def test_an_integrity_test_that_raises_is_reported_as_damage():
    def _raises():
        raise EOFError("Failed the read enough data")
    assert safe_probe._tested(_raises) == "(EOFError: Failed the read enough data)"
    assert safe_probe._tested(lambda: None) is None


def test_inspect_archive_reports_size_and_clean_integrity(tmp_path):
    z = tmp_path / "sized.zip"
    _zip(z, {"a.txt": b"x" * 100, "b.txt": b"y" * 50})
    total, bad = safe_probe._inspect_archive(z)
    assert total == 150
    assert bad is None


def test_inspect_archive_detects_misnamed_zip(tmp_path):
    """A zip with a mangled / extension-less name (Patreon URL-blob attachment)
    is still bomb-guarded + integrity-tested via magic-byte detection."""
    z = tmp_path / "01_https___www.patreon.com_media-u_v3_131083093"
    _zip(z, {"a.txt": b"x" * 100})
    total, bad = safe_probe._inspect_archive(z)
    assert total == 100
    assert bad is None


def _no_integrity_test(monkeypatch):
    def _no_test(_self):
        raise AssertionError("the integrity test ran")
    monkeypatch.setattr(zipfile.ZipFile, "testzip", _no_test)


def test_a_bomb_is_refused_before_the_integrity_test(tmp_path, monkeypatch):
    """Sizes come from the directory, so contents far past the archive's own
    size are refused before anything is decompressed. Called in-process so the
    patched limit takes effect: probe_archive's subprocess re-imports the
    module and wouldn't see it."""
    monkeypatch.setattr(safe_probe, "ARCHIVE_FULL_TEST_BYTES", 10)
    _no_integrity_test(monkeypatch)
    z = tmp_path / "bomb.zip"
    with zipfile.ZipFile(z, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", b"x" * 1_000_000)  # about 1 KB on disk
    status, detail = safe_probe._run_probe(str(z))
    assert status == "error"
    assert "times its own size, past the bomb guard's 20" in detail


def test_an_honest_archive_too_big_to_test_goes_on_to_extract(tmp_path, monkeypatch):
    """A pack whose contents add up to about its own size passes at any size;
    above the full-test size the test is skipped, since it would outlast the
    probe's timeout."""
    monkeypatch.setattr(safe_probe, "ARCHIVE_FULL_TEST_BYTES", 10)
    _no_integrity_test(monkeypatch)
    z = tmp_path / "pack.zip"
    _zip(z, {"a.jpg": b"A" * 5000, "b.jpg": b"B" * 5000})
    assert safe_probe._run_probe(str(z)) == ("ok", None)


def test_an_archive_with_no_room_to_extract_is_deferred(tmp_path, monkeypatch):
    monkeypatch.setattr(safe_probe, "EXTRACT_HEADROOM_BYTES", 1 << 62)
    _no_integrity_test(monkeypatch)
    z = tmp_path / "pack.zip"
    _zip(z, {"a.jpg": b"A" * 64})
    status, detail = safe_probe._run_probe(str(z))
    assert status == "no_room"
    assert detail.endswith("GiB free for extraction")


def test_the_probe_reports_no_room_as_deferred(tmp_path, monkeypatch):
    """The subprocess's verdict, as probe_archive hands it to the importer."""
    import subprocess

    def _says(*_a, **_kw):
        return subprocess.CompletedProcess(
            [], 0, stdout='{"status": "no_room", "detail": "no space"}\n', stderr="",
        )
    monkeypatch.setattr(safe_probe.subprocess, "run", _says)
    res = safe_probe.probe_archive(tmp_path / "pack.zip")
    assert (res.ok, res.deferred, res.crashed, res.reason) == (False, True, False, "no space")


class _FakeRarMember:
    file_size = 10

    def is_dir(self):
        return False

    def needs_password(self):
        return False


class _FakeRar:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def infolist(self):
        return [_FakeRarMember() for _ in range(3)]

    def testrar(self):
        raise AssertionError("the rar test reads the archive once, not file by file")


def _a_rar(monkeypatch, lsar):
    """An archive that reads as a three-file rar, with `lsar` standing in for
    the subprocess run; returns the commands run."""
    from backend.app.services import archive_extractor

    monkeypatch.setattr(archive_extractor, "detect_archive_format", lambda _p: "rar")
    monkeypatch.setattr(archive_extractor, "open_rar", lambda _p: _FakeRar())
    ran = []

    def _record(cmd, **_kw):
        ran.append(cmd)
        return lsar(cmd)
    monkeypatch.setattr(safe_probe.subprocess, "run", _record)
    return ran


def test_a_rar_is_tested_in_one_run_of_lsar(tmp_path, monkeypatch):
    import subprocess

    out = "pack.rar: RAR\na.jpg... OK.\nb.jpg... OK.\nc.jpg... OK.\n3 passed, 0 failed.\n"
    ran = _a_rar(monkeypatch, lambda cmd: subprocess.CompletedProcess(cmd, 0, out, ""))
    assert safe_probe._inspect_archive(tmp_path / "pack.rar") == (30, None)
    assert ran == [["lsar", "-t", str(tmp_path / "pack.rar")]]


def test_a_rar_test_that_runs_out_of_time_is_skipped(tmp_path, monkeypatch):
    import subprocess

    def _slow(cmd):
        raise subprocess.TimeoutExpired(cmd, safe_probe.RAR_TEST_TIMEOUT_SECONDS)
    _a_rar(monkeypatch, _slow)
    assert safe_probe._inspect_archive(tmp_path / "pack.rar") == (30, None)


def test_lsar_output_names_the_file_that_failed():
    assert safe_probe._lsar_failure("p.rar: RAR\na.jpg... OK.\n1 passed, 0 failed.\n") is None
    failed = "p.rar: RAR\na.jpg... OK.\nb.jpg... Wrong checksum!\n1 passed, 1 failed.\n"
    assert safe_probe._lsar_failure(failed) == "b.jpg... Wrong checksum!"
    assert safe_probe._lsar_failure("p.rar: Couldn't open archive.\n") == (
        "p.rar: Couldn't open archive."
    )


def test_probe_video_non_video_is_not_ok(tmp_path):
    """A text file is not a decodable video. Whether ffprobe is present
    (returncode != 0) or absent (OSError → 'unavailable'), the result is
    ok=False. We don't assert on crashed/reason so the test is robust to
    ffprobe presence in CI."""
    f = tmp_path / "nope.txt"
    f.write_text("definitely not a video container")
    res = safe_probe.probe_video(f)
    assert res.ok is False
