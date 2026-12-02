"""verify_integrity — sha + decode/probe per ImageRecord."""

import subprocess

import pytest
from PIL import Image

from backend.app.models import ImageRecord
from backend.app.tasks.maintenance import verify_integrity

pytestmark = pytest.mark.integration


class _Ctx:
    def __init__(self, s):
        self.s = s

    def __enter__(self):
        return self.s

    def __exit__(self, *a):
        return False


def _sf(db_sync):
    class _SM:
        def __call__(self):
            return _Ctx(db_sync)

    return _SM()


def _good_jpeg(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 32), (40, 80, 160)).save(path, "JPEG")


def _rec(db_sync, path, *, sha, mime="image/jpeg"):
    rec = ImageRecord(
        path=str(path), sha256=sha, phash=None, size_bytes=1,
        mime=mime, width=32, height=32, origin="imported_filesystem",
        integrity_status="unknown",
    )
    db_sync.add(rec)
    db_sync.flush()
    return rec


def _sha_of(path):
    import hashlib

    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def test_ok_corrupt_failed_paths(db_sync, tmp_path, monkeypatch):
    from backend.app.tasks import maintenance as m

    good = tmp_path / "good.jpg"
    _good_jpeg(good)
    good2 = tmp_path / "good2.jpg"  # distinct path — image_record.path is unique
    _good_jpeg(good2)
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a real jpeg")
    truncated = tmp_path / "trunc.jpg"
    _good_jpeg(truncated)
    truncated.write_bytes(truncated.read_bytes()[:30])  # break the bitstream

    rec_ok = _rec(db_sync, good, sha=_sha_of(good))
    rec_sha_mismatch = _rec(db_sync, good2, sha="0" * 64)  # bytes intact, sha wrong → corrupt
    rec_decode_fail = _rec(db_sync, truncated, sha=_sha_of(truncated))
    # 'bad' has not-jpeg bytes; sha matches the bad bytes → decode fails
    rec_bad_decode = _rec(db_sync, bad, sha=_sha_of(bad))
    rec_missing = _rec(
        db_sync, tmp_path / "gone.jpg", sha="g" + "0" * 63,
    )
    db_sync.commit()

    monkeypatch.setattr(m, "_sync_session_factory", lambda: _sf(db_sync))

    summary = verify_integrity()
    db_sync.expire_all()
    assert summary["verified"] == 5
    assert summary["partial"] is False
    assert db_sync.get(ImageRecord, rec_ok.id).integrity_status == "ok"
    assert db_sync.get(ImageRecord, rec_sha_mismatch.id).integrity_status == "corrupt"
    assert db_sync.get(ImageRecord, rec_decode_fail.id).integrity_status == "corrupt"
    assert db_sync.get(ImageRecord, rec_bad_decode.id).integrity_status == "corrupt"
    assert db_sync.get(ImageRecord, rec_missing.id).integrity_status == "failed_verification"

    # Idempotent — second run re-derives the same verdict.
    verify_integrity()
    db_sync.expire_all()
    assert db_sync.get(ImageRecord, rec_ok.id).integrity_status == "ok"


def test_video_ffprobe_paths(db_sync, tmp_path, monkeypatch):
    from backend.app.tasks import maintenance as m

    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"fake but consistent video bytes")
    rec = _rec(db_sync, vid, sha=_sha_of(vid), mime="video/mp4")
    db_sync.commit()

    monkeypatch.setattr(m, "_sync_session_factory", lambda: _sf(db_sync))

    # Case A: ffprobe succeeds → ok
    def _run_ok(args, **kw):
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(m.subprocess, "run", _run_ok)
    verify_integrity()
    db_sync.expire_all()
    assert db_sync.get(ImageRecord, rec.id).integrity_status == "ok"

    # Case B: ffprobe non-zero → corrupt
    def _run_bad(args, **kw):
        return subprocess.CompletedProcess(args, 1, b"", b"err")

    monkeypatch.setattr(m.subprocess, "run", _run_bad)
    verify_integrity()
    db_sync.expire_all()
    assert db_sync.get(ImageRecord, rec.id).integrity_status == "corrupt"

    # Case C: ffprobe times out → corrupt
    def _run_timeout(args, **kw):
        raise subprocess.TimeoutExpired(cmd=args, timeout=10)

    monkeypatch.setattr(m.subprocess, "run", _run_timeout)
    verify_integrity()
    db_sync.expire_all()
    assert db_sync.get(ImageRecord, rec.id).integrity_status == "corrupt"

    # Case D: ffprobe binary missing → failed_verification
    def _run_missing(args, **kw):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(m.subprocess, "run", _run_missing)
    verify_integrity()
    db_sync.expire_all()
    assert db_sync.get(ImageRecord, rec.id).integrity_status == "failed_verification"


def test_a_pass_runs_in_chunks_and_a_new_pass_takes_over(
    db_sync, tmp_path, monkeypatch, _redis_markers,
):
    """A pass over the library is a chain of time-boxed chunks, each handing on
    from the last image it checked, so no single task outruns its time limit. A
    new pass takes over; a chunk of the pass it replaced stops unrun."""
    from backend.app.tasks import maintenance as m

    recs = []
    for i in range(3):
        path = tmp_path / f"g{i}.jpg"
        # A colour each, so the files differ: image_record.sha256 is unique.
        Image.new("RGB", (32, 32), (40 + 60 * i, 80, 160)).save(path, "JPEG")
        recs.append(_rec(db_sync, path, sha=_sha_of(path)))
    db_sync.commit()
    ids = [r.id for r in recs]

    monkeypatch.setattr(m, "_sync_session_factory", lambda: _sf(db_sync))
    monkeypatch.setattr(m, "VERIFY_PAGE", 1)
    monkeypatch.setattr(m, "_VERIFY_CHUNK_SECONDS", 0)
    queued: list[int] = []
    monkeypatch.setattr(m.verify_integrity, "delay", queued.append)

    first = verify_integrity()
    assert (first["verified"], first["partial"]) == (1, True)
    assert queued == [ids[0]]
    verify_integrity(ids[0])
    assert queued == [ids[0], ids[1]]

    # A new pass starts over; the old pass's next chunk is now stale.
    verify_integrity()
    assert verify_integrity(ids[1])["skipped"]

    # The new pass carries on to the end, then clears its cursor.
    verify_integrity(ids[0])
    verify_integrity(ids[1])
    last = verify_integrity(ids[2])
    assert (last["verified"], last["partial"]) == (0, False)
    assert m._VERIFY_CURSOR not in _redis_markers.keys
    db_sync.expire_all()
    assert {db_sync.get(ImageRecord, i).integrity_status for i in ids} == {"ok"}
