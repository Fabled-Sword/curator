"""Subprocess-isolated media probes (Layer 3 of import resilience).

A malformed video or archive can hard-crash the worker process — a
decoder OOM, a native-lib segfault, or a decompression bomb. A hard
crash leaves no terminal flip, so the recovery sweep re-queues the row
and it crashes again: a poison-pill loop (the Layer-1 cap is the
backstop, but isolating the crash is better — the file gets a clean
terminal failure and the worker never dies).

These probes run the risky read in a way that contains the blast:

- Video: `ffprobe` is a separate binary, so a crash decoding the
  container kills only ffprobe (non-zero exit), never the worker. Also
  returns width/height, which the importer didn't previously capture
  for videos.
- Archive: a size guard (refuses a decompression bomb, or contents the
  extraction disk has no room for, before anything is decompressed) plus an
  integrity test in a spawned child
  (catches native-lib crashes on a malformed archive). A child segfault
  / OOM shows up as a non-zero exit code, not a dead worker.

Images are intentionally NOT probed here: Pillow raises (it doesn't
segfault) on the realistic corrupt-image cases, the importer already
catches that as an invalid_image skip, and a subprocess per image would
wreck deep-scan throughput on a large library. Add an image branch only
if a real image-induced worker crash is ever observed.

Operator-requested 2026-05-28 (Layer 3).
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

VIDEO_PROBE_TIMEOUT_SECONDS = 60
ARCHIVE_PROBE_TIMEOUT_SECONDS = 120
# The rar integrity test's own limit, inside the probe's, so the size check and
# listing before it still finish and a test that can't is skipped rather than
# failing the archive.
RAR_TEST_TIMEOUT_SECONDS = 90
# `lsar -t` closes with "<passed> passed, <failed> failed."
_LSAR_TALLY = re.compile(r"\d+ passed, (\d+) failed\.")
# An archive whose contents add up to at most this is tested member by member
# before extraction. Above it the test is skipped: it decompresses everything,
# which on a multi-gigabyte pack outlasts the probe's timeout, and extraction's
# own whole-member check keeps only the files that come out complete.
ARCHIVE_FULL_TEST_BYTES = 4 * 1024 * 1024 * 1024
# Above ARCHIVE_FULL_TEST_BYTES, an archive whose contents are more than this
# many times its own size is refused as a decompression bomb. Pictures and video
# barely compress, so a real pack runs close to 1:1; a bomb runs to hundreds or
# thousands.
MAX_ARCHIVE_EXPANSION = 20
# Free space left on the extraction disk once an archive's contents are written
# to it. The disk is the host's, shared with everything else running there.
EXTRACT_HEADROOM_BYTES = 2 * 1024 * 1024 * 1024

# Repo root for the subprocess cwd so `python -m backend.app.utils.*`
# resolves regardless of where Celery / pytest started. backend/app/utils
# = parents[0]; backend/app = parents[1]; backend = parents[2]; repo root
# = parents[3].
_REPO_ROOT = Path(__file__).resolve().parents[3]
_PROBE_RUNNER_MODULE = "backend.app.utils._archive_probe_runner"


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    # crashed=True means the probe HARD-FAILED (subprocess killed by a
    # signal, OOM, or timeout) — the poison-pill signature. crashed=False
    # with ok=False means a clean rejection (an unreadable container,
    # bomb-size-exceeded). Callers map crashed → a terminal 'failed',
    # clean → a 'skipped'/'failed' of their choosing.
    crashed: bool = False
    # With ok=True, a reason names a member that failed the integrity test.
    # The archive is still safe to extract (the test failed cleanly, not by
    # crashing), and extract_archive keeps the members that come out whole.
    reason: str | None = None
    # ok=False because every file in the archive is encrypted: it is whole,
    # but nothing in it can be read without its password.
    locked: bool = False
    # ok=False because the extraction disk has no room for the contents now.
    # Nothing is wrong with the archive, so it is left unchecked for the next
    # re-extract to try again.
    deferred: bool = False
    width: int | None = None
    height: int | None = None
    # Container duration in seconds (videos only) — the Tier-1 video near-dup
    # key. None when not a video / ffprobe didn't report it.
    duration: float | None = None


def probe_video(path: Path, *, timeout: float = VIDEO_PROBE_TIMEOUT_SECONDS) -> ProbeResult:
    """Validate a video container + first video stream via ffprobe."""
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                # format=duration is the reliable container duration (stream
                # duration is often N/A for remuxed/streamed mp4) — the
                # video near-dup key.
                "-show_entries", "stream=width,height:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return ProbeResult(ok=False, crashed=True, reason="ffprobe timed out")
    except OSError as exc:
        # ffprobe missing / not executable — environmental, not the
        # file's fault. Treat as a clean non-crash failure so the import
        # path can decide (it currently proceeds without dims).
        return ProbeResult(ok=False, crashed=False, reason=f"ffprobe unavailable: {exc}")
    if out.returncode != 0:
        return ProbeResult(
            ok=False, crashed=False,
            reason=f"ffprobe rejected the file: {out.stderr.strip()[:200]}",
        )
    try:
        parsed = json.loads(out.stdout) or {}
    except json.JSONDecodeError as exc:
        return ProbeResult(ok=False, crashed=False, reason=f"ffprobe output parse failed: {exc}")
    streams = parsed.get("streams") or []
    if not streams:
        return ProbeResult(ok=False, crashed=False, reason="no decodable video stream")
    duration = None
    raw_dur = (parsed.get("format") or {}).get("duration")
    try:
        duration = float(raw_dur) if raw_dur is not None else None
    except (TypeError, ValueError):
        duration = None
    return ProbeResult(
        ok=True, width=streams[0].get("width"), height=streams[0].get("height"),
        duration=duration,
    )


def probe_archive(path: Path, *, timeout: float = ARCHIVE_PROBE_TIMEOUT_SECONDS) -> ProbeResult:
    """Bomb-size guard + isolated integrity test for an archive.

    Runs via subprocess (not multiprocessing.Process) because Celery's
    prefork worker pool is daemon-mode and Python's multiprocessing
    forbids daemon processes from spawning children ("AssertionError:
    daemonic processes are not allowed to have children"). subprocess
    has no such restriction and still gives the crash isolation: a probe
    segfault/OOM exits non-zero rather than killing the worker.
    """
    try:
        result = subprocess.run(
            [sys.executable, "-m", _PROBE_RUNNER_MODULE, str(path)],
            capture_output=True, text=True, timeout=timeout,
            cwd=str(_REPO_ROOT),
        )
    except subprocess.TimeoutExpired:
        return ProbeResult(ok=False, crashed=True, reason="archive probe timed out")
    if result.returncode != 0:
        # Negative = killed by signal (segfault); positive = unhandled
        # exception or OOM-kill. Either way: poison-pill signature.
        return ProbeResult(
            ok=False, crashed=True,
            reason=f"archive probe crashed (exit {result.returncode})",
        )
    last_line = result.stdout.strip().splitlines()[-1:] or [""]
    try:
        outcome = json.loads(last_line[0])
    except json.JSONDecodeError as exc:
        return ProbeResult(
            ok=False, crashed=True,
            reason=f"archive probe produced no parseable result: {exc}",
        )
    if outcome.get("status") == "ok":
        return ProbeResult(ok=True)
    if outcome.get("status") == "damaged":
        return ProbeResult(ok=True, reason=outcome.get("detail"))
    if outcome.get("status") == "locked":
        return ProbeResult(ok=False, locked=True, reason=outcome.get("detail"))
    if outcome.get("status") == "no_room":
        return ProbeResult(ok=False, deferred=True, reason=outcome.get("detail"))
    return ProbeResult(
        ok=False, crashed=False,
        reason=outcome.get("detail") or "archive probe rejected",
    )


def _run_probe(path_str: str) -> tuple[str, str | None]:
    """Pure-Python body of the archive probe — bomb-guard + integrity test.

    Returns ('ok', None), ('damaged', reason), ('locked', reason),
    ('no_room', reason) or ('error', reason). 'damaged' is an archive whose
    directory reads but where a member fails the test (a download cut off
    part-way, one corrupted file, some files encrypted): it goes on to
    extraction, which keeps the members that come out whole. 'locked' is an
    archive whose every file, or whose file list, is encrypted: it is whole,
    but needs its password. 'no_room' is an archive whose contents don't fit on
    the extraction disk just now. Caught exceptions become clean 'error'
    rejections; uncaught crashes in the subprocess become non-zero exit codes
    (poison-pill signature) handled by probe_archive.

    Exposed at the module level so the subprocess runner and tests both
    call the same code path.
    """
    path = Path(path_str)
    try:
        _total, test_bad = _inspect_archive(path)
    except _Locked as exc:
        return ("locked", str(exc))
    except _NoRoom as exc:
        return ("no_room", str(exc))
    except _Bomb as exc:
        return ("error", str(exc))
    except Exception as exc:  # noqa: BLE001 — clean rejection
        # rarfile and py7zr refuse to list an archive whose file list is
        # itself encrypted.
        if type(exc).__name__ == "PasswordRequired":
            return ("locked", "its file list is encrypted")
        return ("error", f"{type(exc).__name__}: {exc}")
    if test_bad is not None:
        if test_bad.startswith(_PARTLY_LOCKED):
            return ("damaged", test_bad)
        return ("damaged", f"integrity test failed: {test_bad}")
    return ("ok", None)


class _Locked(Exception):
    """Every file in the archive is encrypted; the message says how many."""


class _Bomb(Exception):
    """The archive expands far past its own size; the message says how far."""


class _NoRoom(Exception):
    """The archive's contents don't fit on the extraction disk just now."""


def _gib(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GiB"


def _sized(path: Path, total: int | None) -> bool:
    """Whether an archive whose contents add up to `total` may be extracted,
    and whether to test it first. Raises _NoRoom when the contents would leave
    less than EXTRACT_HEADROOM_BYTES free where extraction writes, and _Bomb
    when they pass ARCHIVE_FULL_TEST_BYTES at more than MAX_ARCHIVE_EXPANSION
    times the archive's own size. Returns whether to run the integrity test:
    not above ARCHIVE_FULL_TEST_BYTES. An archive whose directory gives no
    total is tested."""
    if total is None:
        return True
    room = shutil.disk_usage(tempfile.gettempdir()).free - EXTRACT_HEADROOM_BYTES
    if total > room:
        raise _NoRoom(
            f"its contents ({_gib(total)}) need more than the "
            f"{_gib(max(room, 0))} free for extraction"
        )
    if total <= ARCHIVE_FULL_TEST_BYTES:
        return True
    expansion = total / max(path.stat().st_size, 1)
    if expansion > MAX_ARCHIVE_EXPANSION:
        raise _Bomb(
            f"its contents ({_gib(total)}) are {expansion:.0f} times its own size, "
            f"past the bomb guard's {MAX_ARCHIVE_EXPANSION}"
        )
    return False


# How the damage note of an archive with only some files encrypted begins.
_PARTLY_LOCKED = "password-protected"


def _encrypted(locked: int, files: int) -> str | None:
    """What `locked` encrypted files out of `files` mean for the probe: None
    when there are none, the damage to report when only some are (the others
    still extract), and _Locked when all of them are."""
    if not locked:
        return None
    if locked == files:
        raise _Locked(f"{locked} of {files} files are encrypted")
    return f"{_PARTLY_LOCKED}: {locked} of {files} files are encrypted"


def _inspect_archive(path: Path):
    """Return (total_uncompressed_bytes | None, damage | None) for the
    archive, where damage names what failed the integrity test, or how many
    files are encrypted when only some are. Raises _Locked when every file is
    encrypted. Format detected by extension OR magic bytes (so a mis-named
    archive is still bomb-guarded + integrity-tested, matching the extractor's
    gate); raises when the container itself can't be opened or listed (caught
    by the child as a clean rejection).

    The size total comes from the archive's directory, so a bomb, or an
    archive too big for the disk, is refused before the integrity test
    decompresses anything (`_sized`). Encryption is read from the directory
    too, before the test, which would otherwise report the first encrypted
    file as damage."""
    from ..services.archive_extractor import detect_archive_format, open_rar

    fmt = detect_archive_format(path)
    if fmt == "zip":
        import zipfile

        with zipfile.ZipFile(path) as zf:
            total = sum(zi.file_size for zi in zf.infolist())
            test = _sized(path, total)
            files = [zi for zi in zf.infolist() if not zi.is_dir()]
            # Bit 0 of a member's flags marks it encrypted (ZipCrypto or AES).
            locked = _encrypted(sum(bool(zi.flag_bits & 0x1) for zi in files), len(files))
            if locked or not test:
                return total, locked
            return total, _tested(zf.testzip)  # the first bad member's name
    if fmt == "rar":
        # A lone later volume of a split set opens on its own; the file carried
        # over from the missing volume then fails the test as damage.
        with open_rar(path) as rf:
            total = sum(getattr(ri, "file_size", 0) for ri in rf.infolist())
            test = _sized(path, total)
            files = [ri for ri in rf.infolist() if not ri.is_dir()]
            locked = _encrypted(sum(bool(ri.needs_password()) for ri in files), len(files))
            if locked or not test:
                return total, locked
        return total, _rar_tested(path)
    if fmt == "7z":
        import py7zr

        with py7zr.SevenZipFile(path, "r") as zf:
            info = zf.archiveinfo()
            total = getattr(info, "uncompressed", None)
            test = _sized(path, total)
            # A 7z encrypts its folders as a whole, so it says only whether
            # the archive needs a password.
            if zf.needs_password():
                raise _Locked("its files are encrypted")
            if not test:
                return total, None
            ok = _tested(zf.test)  # True / None when all members pass
            if ok in (True, None):
                return total, None
            return total, ok if isinstance(ok, str) else "7z test reported corruption"
    # Not a recognised archive — nothing to test; treat as clean.
    return None, None


def _rar_tested(path: Path) -> str | None:
    """Test a rar archive in one `lsar -t` run: None when every file passes,
    else what failed. rarfile's own test opens each file with a separate unar
    run that reads the archive again, so a pack of a thousand pictures takes
    many times longer than reading it once, and even a few hundred megabytes
    outlast the probe's timeout. A test that
    can't finish within RAR_TEST_TIMEOUT_SECONDS is skipped, as for an archive
    over ARCHIVE_FULL_TEST_BYTES: extraction keeps only the files that come
    out whole."""
    try:
        run = subprocess.run(
            ["lsar", "-t", str(path)], capture_output=True, text=True,
            timeout=RAR_TEST_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None
    return _lsar_failure(run.stdout + run.stderr)


def _lsar_failure(output: str) -> str | None:
    """What `lsar -t` output says failed: None when its closing tally reads
    '<n> passed, 0 failed.', else the first file not marked OK, or the last
    line it wrote when there is no tally (it could not read the archive)."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    tally = next((ln for ln in reversed(lines) if _LSAR_TALLY.fullmatch(ln)), None)
    if tally is not None and _LSAR_TALLY.fullmatch(tally).group(1) == "0":
        return None
    bad = next((ln for ln in lines[1:] if ln != tally and not ln.endswith("... OK.")), None)
    return (bad or (lines[-1] if lines else "lsar wrote nothing"))[:300]


def _tested(test):
    """Run an archive library's integrity test. Its own result, or the error
    it raised as a short '(Type: message)' string: a member that won't
    decompress raises from some libraries (zipfile on a truncated member)
    rather than being reported."""
    try:
        return test()
    except Exception as exc:  # noqa: BLE001 — the damage is the answer
        return f"({type(exc).__name__}: {exc})"[:300]
