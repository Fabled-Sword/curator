"""Best-effort archive member extraction (filesystem-import aid).

zip/cbz via stdlib zipfile, plus a reader of its own for WinZip-AES members,
which zipfile can't decrypt; rar via rarfile (needs the unar binary); 7z via
py7zr (pure-Python). NEVER raises: when an archive can't be extracted whole,
the context yields the members that came out complete (none, if the archive
can't be read at all), and the caller still preserves the archive file
itself as a PostAttachment, so nothing is lost.

An encrypted archive is extracted with its password (`extract_archive(...,
password=)`); `opens_with` says whether a password is the right one.
"""

import hashlib
import hmac
import logging
import shutil
import struct
import zipfile
import zlib
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

log = logging.getLogger(__name__)

ARCHIVE_EXTS = {".zip", ".cbz", ".rar", ".7z"}

# A zip member encrypted with WinZip AES records this as its compression
# method, and its real method in the 0x9901 extra field.
_WINZIP_AES = 99

# Magic-byte signatures, so an archive with a mangled / extension-less filename
# is still recognised. Patreon attachment download URLs sanitize to names like
# `01_https___www.patreon.com_media-u_v3_131083093`, whose `Path.suffix` is junk
# (`.com_media-u_v3_131083093`), never `.zip` — an extension-only gate filed
# those as opaque PostAttachments and NEVER extracted them. Detection is by extension first (cheap), then header sniff.
_RAR_MAGIC = b"Rar!\x1a\x07"
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"


def detect_archive_format(path: Path) -> str | None:
    """Return "zip" | "rar" | "7z" for an archive, else None.

    Trusts a known extension first, then falls back to magic-byte sniffing so a
    mis-named or extension-less archive is still handled. (zip covers .cbz too.)
    """
    ext = Path(path).suffix.lower()
    if ext in (".zip", ".cbz"):
        return "zip"
    if ext == ".rar":
        return "rar"
    if ext == ".7z":
        return "7z"
    try:
        if zipfile.is_zipfile(path):
            return "zip"
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return None
    if head.startswith(_RAR_MAGIC):
        return "rar"
    if head.startswith(_7Z_MAGIC):
        return "7z"
    return None


def is_archive(path: Path) -> bool:
    return detect_archive_format(path) is not None


# Files that only a program ships: executables and libraries, and the packed
# data and compiled scripts of the common game engines (Ren'Py, Unity, Godot,
# RPG Maker, Python builds). An archive holding any of them is a game or app
# build. Its images are sprites, UI and CGs bundled for the program, not art
# for the library, so the archive is kept whole as an attachment.
SOFTWARE_EXTS = frozenset({
    ".exe", ".msi", ".dll", ".so", ".dylib", ".apk",
    ".rpa", ".rpyc", ".rpy", ".pyc", ".pyo",
    ".pak", ".pck", ".unity3d", ".assets", ".ress",
    ".rgssad", ".rgss2a", ".rgss3a", ".rxdata", ".rvdata", ".rvdata2",
})


def member_names(path: Path) -> list[str]:
    """Every member name in the archive, read from its directory without
    decompressing anything. Empty when the archive can't be listed."""
    try:
        fmt = detect_archive_format(path)
        if fmt == "zip":
            with zipfile.ZipFile(path) as zf:
                return zf.namelist()
        if fmt == "rar":
            with open_rar(path) as rf:
                return rf.namelist()
        if fmt == "7z":
            import py7zr

            with py7zr.SevenZipFile(path, "r") as zf:
                return zf.getnames()
    except Exception as exc:
        log.warning("archive listing failed for %s: %s", path, exc)
    return []


# Member timestamps outside this range are a camera or archiver clock that was
# never set (1980-01-01 is zip's zero date) or one set wrong, not a real date.
_EARLIEST_MEMBER_TIME = datetime(1990, 1, 1, tzinfo=UTC)


def newest_member_time(path: Path) -> datetime | None:
    """When the archive's newest file was last changed, as the archive itself
    records it (zip and rar per member, 7z per member's creation time). It is
    the date to give pictures that came out of an archive with no post: close
    to when the archive was made, where the import time is only when it was
    found. Times are read as UTC. None when no member carries a usable time."""
    raw: list = []
    try:
        fmt = detect_archive_format(path)
        if fmt == "zip":
            with zipfile.ZipFile(path) as zf:
                raw = [i.date_time for i in zf.infolist() if not i.is_dir()]
        elif fmt == "rar":
            with open_rar(path) as rf:
                raw = [i.date_time for i in rf.infolist() if not i.is_dir()]
        elif fmt == "7z":
            import py7zr

            with py7zr.SevenZipFile(path, "r") as zf:
                raw = [f.creationtime for f in zf.list() if not f.is_directory]
    except Exception as exc:  # noqa: BLE001 — no date is a usable answer
        log.warning("archive member times unreadable for %s: %s", path, exc)
        return None
    now = datetime.now(UTC)
    usable = [t for t in map(_as_utc, raw)
              if t is not None and _EARLIEST_MEMBER_TIME <= t <= now]
    return max(usable) if usable else None


def _as_utc(value) -> datetime | None:
    """A member's recorded time (a datetime, or zip/rar's (y, m, d, H, M, S)
    tuple) as an aware UTC datetime; None when absent or not a real date."""
    try:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        if value:
            return datetime(*value[:6], tzinfo=UTC)
    except (TypeError, ValueError):
        pass
    return None


def software_marker(path: Path) -> str | None:
    """The first member that marks the archive as a software build, or None."""
    for name in member_names(path):
        if Path(name).suffix.lower() in SOFTWARE_EXTS:
            return name
    return None


def _file_entries(
    path: Path, fmt: str, password: str | None = None,
) -> list[tuple[str, int, int | None]]:
    """(name, size, crc32) for every regular-file member, from the archive's
    own directory. crc32 is None where the format doesn't record one: a
    WinZip-AES member's zero CRC (AE-2), whose check is the reader's MAC.
    The password is needed to list an archive whose file list is encrypted."""
    if fmt == "zip":
        with zipfile.ZipFile(path) as zf:
            return [(i.filename, i.file_size,
                     None if i.compress_type == _WINZIP_AES and not i.CRC else i.CRC)
                    for i in zf.infolist() if not i.is_dir()]
    if fmt == "rar":
        with open_rar(path, password) as rf:
            return [(i.filename, i.file_size, i.CRC)
                    for i in rf.infolist() if not i.is_dir()]
    if fmt == "7z":
        import py7zr

        with py7zr.SevenZipFile(path, "r", password=password) as zf:
            return [(f.filename, f.uncompressed, f.crc32)
                    for f in zf.list() if not f.is_directory]
    return []


def open_rar(path: Path, password: str | None = None):
    """A RarFile for `path`. A later volume of a split set whose first volume
    isn't beside it is opened on its own (`part_only`): the files wholly
    inside it can still be read, and only the one carried over from the
    missing volume is lost."""
    import rarfile

    try:
        rf = rarfile.RarFile(path)
    except rarfile.NeedFirstVolume:
        rf = rarfile.RarFile(path, part_only=True)
    if password is not None:
        rf.setpassword(password)
    return rf


def _winzip_aes(path: Path, zi: zipfile.ZipInfo, password: bytes, dst) -> None:
    """Decrypt one WinZip-AES zip member into `dst`, streaming. Raises
    ValueError on a wrong password (the 2-byte check derived with the key) or
    a member whose authentication code or CRC doesn't match, and
    NotImplementedError for a real method other than stored or deflate."""
    from Cryptodome.Cipher import AES
    from Cryptodome.Util import Counter

    extra, at, aes = zi.extra, 0, None
    while at + 4 <= len(extra):
        tag, size = struct.unpack("<HH", extra[at:at + 4])
        if tag == 0x9901 and size >= 7:
            aes = struct.unpack("<H2sBH", extra[at + 4:at + 11])
        at += 4 + size
    if aes is None or aes[2] not in (1, 2, 3):
        raise ValueError("no WinZip AES field")
    version, _vendor, strength, method = aes
    if method not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise NotImplementedError(f"compression method {method} under AES")
    keylen = 8 + 8 * strength  # AES-128, -192 or -256
    with open(path, "rb") as fh:
        fh.seek(zi.header_offset)
        head = fh.read(30)
        if head[:4] != b"PK\x03\x04":
            raise ValueError("no local header")
        name_len, extra_len = struct.unpack("<HH", head[26:30])
        fh.seek(zi.header_offset + 30 + name_len + extra_len)
        salt = fh.read(keylen // 2)
        derived = hashlib.pbkdf2_hmac("sha1", password, salt, 1000, 2 * keylen + 2)
        if fh.read(2) != derived[2 * keylen:]:
            raise ValueError("wrong password")
        mac = hmac.new(derived[keylen:2 * keylen], digestmod=hashlib.sha1)
        cipher = AES.new(derived[:keylen], AES.MODE_CTR,
                         counter=Counter.new(128, initial_value=1, little_endian=True))
        inflate = zlib.decompressobj(-15) if method == zipfile.ZIP_DEFLATED else None
        crc, left = 0, zi.compress_size - keylen // 2 - 2 - 10
        while left > 0:
            block = fh.read(min(left, 1 << 20))
            if not block:
                raise ValueError("member cut off")
            left -= len(block)
            mac.update(block)
            plain = cipher.decrypt(block)
            if inflate is not None:
                plain = inflate.decompress(plain)
            crc = zlib.crc32(plain, crc)
            dst.write(plain)
        if inflate is not None:
            tail = inflate.flush()
            crc = zlib.crc32(tail, crc)
            dst.write(tail)
        if not hmac.compare_digest(mac.digest()[:10], fh.read(10)):
            raise ValueError("authentication code mismatch")
    if version == 1 and crc != zi.CRC:
        raise ValueError("CRC mismatch")


def _zip_member(zf: zipfile.ZipFile, path: Path, zi: zipfile.ZipInfo,
                base: Path, password: str | None) -> None:
    """Extract one zip member under `base`, decrypting it with `password`
    when it is encrypted. Written under a temporary name and renamed once
    whole, so a member that fails leaves nothing behind; a name that would
    land outside `base` raises."""
    target = base / zi.filename
    target.resolve().relative_to(base.resolve())
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".fc-part")
    pwd = password.encode() if password is not None else None
    try:
        with open(part, "wb") as dst:
            if zi.compress_type == _WINZIP_AES:
                if pwd is None:
                    raise RuntimeError(f"{zi.filename} is encrypted, password required")
                _winzip_aes(path, zi, pwd, dst)
            else:
                with zf.open(zi, pwd=pwd) as src:
                    shutil.copyfileobj(src, dst, 1 << 20)
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _extract_all(path: Path, fmt: str, base: Path, password: str | None) -> None:
    """Extract every member under `base`. With a password, a zip's members
    are taken one at a time, so one that won't decrypt costs only itself."""
    if fmt == "zip":
        with zipfile.ZipFile(path) as zf:
            if password is None:
                zf.extractall(base)
                return
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                try:
                    _zip_member(zf, path, zi, base, password)
                except Exception as exc:  # noqa: BLE001 — this member is unreadable
                    log.warning("zip member %s not extracted: %s", zi.filename, exc)
    elif fmt == "rar":
        with open_rar(path, password) as rf:
            rf.extractall(base)
    elif fmt == "7z":
        import py7zr

        with py7zr.SevenZipFile(path, "r", password=password) as zf:
            zf.extractall(base)


def opens_with(path: Path, password: str) -> bool:
    """Whether `password` decrypts the archive. Its smallest encrypted file
    with any content is extracted with it and must come out whole: a wrong
    password fails the format's own check (zip and 7z before any data is
    read, rar on its first block) or, failing that, the file's CRC."""
    fmt = detect_archive_format(path)
    if fmt is None:
        return False
    try:
        if fmt == "zip":
            with zipfile.ZipFile(path) as zf:
                locked = {i.filename for i in zf.infolist()
                          if not i.is_dir() and i.flag_bits & 0x1 and i.file_size}
            entries = [e for e in _file_entries(path, fmt) if e[0] in locked]
        else:
            entries = [e for e in _file_entries(path, fmt, password) if e[1]]
        if not entries:
            return False
        name, size, crc = min(entries, key=lambda e: e[1])
        with TemporaryDirectory(prefix="fc_pw_") as tmp:
            base = Path(tmp)
            if fmt == "zip":
                with zipfile.ZipFile(path) as zf:
                    _zip_member(zf, path, zf.getinfo(name), base, password)
            elif fmt == "rar":
                with open_rar(path, password) as rf:
                    rf.extract(name, base)
            else:
                import py7zr

                with py7zr.SevenZipFile(path, "r", password=password) as zf:
                    zf.extract(path=base, targets=[name])
            return _whole(base, name, size, crc) is not None
    except Exception:  # noqa: BLE001 — any failure means the password doesn't open it
        return False


def _crc32(path: Path) -> int:
    crc = 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            crc = zlib.crc32(block, crc)
    return crc


def _whole(base: Path, name: str, size: int, crc: int | None) -> Path | None:
    """The extracted file for `name` when it came out complete: inside the
    temp dir, the size the archive records, and the same CRC when one is
    recorded. A member cut off part-way fails this and is left out."""
    p = base / name
    try:
        p.resolve().relative_to(base.resolve())
        if not p.is_file() or p.stat().st_size != size:
            return None
        if crc is not None and _crc32(p) != crc:
            return None
    except (OSError, ValueError):
        return None
    return p


def _kept(entries, base: Path) -> list[tuple[str, Path]]:
    return sorted((name, p) for name, size, crc in entries
                  if (p := _whole(base, name, size, crc)) is not None)


def _salvage(
    path: Path, fmt: str, base: Path, password: str | None = None,
) -> list[tuple[str, Path]]:
    """The members that can still be read after a whole-archive extract
    failed. A truncated last file or one damaged member stops extractall,
    but the members around it are often intact: zip and rar members are
    retried one at a time (a 7z is usually solid, where each retry would
    decompress everything before it), and only files that pass `_whole` are
    kept."""
    entries = _file_entries(path, fmt, password)
    missing = [e for e in entries if _whole(base, *e) is None]
    if missing and fmt in ("zip", "rar"):
        opened = zipfile.ZipFile(path) if fmt == "zip" else open_rar(path, password)
        with opened as arc:
            for name, _size, _crc in missing:
                try:
                    if fmt == "zip":
                        _zip_member(arc, path, arc.getinfo(name), base, password)
                    else:
                        arc.extract(name, base)
                except Exception:  # noqa: BLE001 — this member is unreadable
                    continue
    return _kept(entries, base)


@contextmanager
def extract_archive(path: Path, password: str | None = None):
    """Context manager yielding a list of (member_name, extracted_path)
    for every regular-file member. Temp dir is removed on exit. Members
    are only ever under the temp dir (libs' safe extractall + rglob from
    base). Fail-soft: when the archive can't be extracted whole, it yields
    the members that came out complete (`_salvage`), and [] when none did.

    With a password, only members that check out whole against the
    archive's directory are yielded: a stored 7z decrypted with the wrong
    key comes out as noise of the right length, with no decoder to fail."""
    tmp = TemporaryDirectory(prefix="fc_arch_")
    base = Path(tmp.name)
    members: list[tuple[str, Path]] = []
    try:
        fmt = detect_archive_format(path)
        try:
            if fmt is not None:
                _extract_all(path, fmt, base, password)
            if password is not None and fmt is not None:
                members = _kept(_file_entries(path, fmt, password), base)
            else:
                members = [(str(p.relative_to(base)), p)
                           for p in sorted(base.rglob("*")) if p.is_file()]
        except Exception as exc:
            try:
                members = _salvage(path, fmt, base, password) if fmt else []
            except Exception:  # noqa: BLE001 — the directory itself is unreadable
                members = []
            log.warning("archive extract failed for %s: %s (%d member(s) kept whole)",
                        path, exc, len(members))
        yield members
    finally:
        tmp.cleanup()
