"""Test doubles shared across modules.

A double written twice in one change, in two test modules, for the same
reason belongs in one place — and a file of its own rather than
`conftest.py`, which is where fixtures live and gets imported by pytest on its
own terms.
"""

from __future__ import annotations

import contextlib

from PIL import Image, ImageDraw, ImageFont


def bound_session_factory(session):
    """Stands in for a task's sync sessionmaker: each call hands out the test's
    own session, so the task runs in the test's transaction and sees the rows
    the test seeded. Leaving the task's `with` block neither commits nor
    closes it. Patch it over the task module's `_sync_session_factory` as
    `lambda: bound_session_factory(db_sync)`."""
    return lambda: contextlib.nullcontext(session)


class RecordingSession:
    """A session double that COLLECTS statements instead of running them.

    Two production paths now own a sync session and write through it — the
    sizing sweep's lane samples and its roster refresh — while this suite is
    async. Rather than reimplement either writer (which would test a copy),
    a test hands one of these in, then either asserts on what was collected or
    replays the statements on the real async session.

    Lives here because it was written twice in one change, in two test
    modules, for the same reason.
    """

    def __init__(self):
        self.stmts: list = []
        self.commits = 0

    def execute(self, stmt):
        self.stmts.append(stmt)

    def commit(self) -> None:
        self.commits += 1


def mark_zip_encrypted(path, names=None) -> None:
    """Mark members of a zip as encrypted, in their local and central headers,
    without encrypting anything. zipfile can't write an encrypted zip, and on
    reading it refuses a marked member for want of a password exactly as it
    does a real one. `names` limits it to those members; None marks them all."""
    data = bytearray(path.read_bytes())
    # (signature, offset of the flags, of the name's length, of the name)
    for sig, flags_at, len_at, name_at in (
        (b"PK\x03\x04", 6, 26, 30),
        (b"PK\x01\x02", 8, 28, 46),
    ):
        i = data.find(sig)
        while i != -1:
            n = int.from_bytes(data[i + len_at:i + len_at + 2], "little")
            name = data[i + name_at:i + name_at + n].decode()
            if names is None or name in names:
                data[i + flags_at] |= 0x01
            i = data.find(sig, i + 4)
    path.write_bytes(bytes(data))


def _zipcrypto(data: bytes, password: bytes, crc: int) -> bytes:
    """`data` encrypted with traditional PKWARE (ZipCrypto) encryption, behind
    the 12-byte header whose last byte is the CRC's high byte."""
    import os
    import zlib

    def step(key, byte):
        return zlib.crc32(bytes([byte]), key ^ 0xFFFFFFFF) ^ 0xFFFFFFFF

    keys = [0x12345678, 0x23456789, 0x34567890]

    def update(byte):
        keys[0] = step(keys[0], byte)
        keys[1] = ((keys[1] + (keys[0] & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        keys[2] = step(keys[2], keys[1] >> 24)

    for byte in password:
        update(byte)
    out = bytearray()
    for byte in os.urandom(11) + bytes([crc >> 24]) + data:
        t = (keys[2] | 2) & 0xFFFF
        out.append(byte ^ (((t * (t ^ 1)) >> 8) & 0xFF))
        update(byte)
    return bytes(out)


def _winzip_aes256(data: bytes, password: bytes) -> bytes:
    """`data` as a WinZip AES-256 member's payload: salt, password check,
    AES-CTR ciphertext and the 10-byte HMAC-SHA1 authentication code."""
    import hashlib
    import hmac
    import os

    from Cryptodome.Cipher import AES
    from Cryptodome.Util import Counter

    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha1", password, salt, 1000, 66)
    body = AES.new(key[:32], AES.MODE_CTR,
                   counter=Counter.new(128, initial_value=1, little_endian=True)).encrypt(data)
    return salt + key[64:] + body + hmac.new(key[32:64], body, hashlib.sha1).digest()[:10]


def write_encrypted_zip(path, members: dict[str, bytes], password: str, *, aes: bool) -> None:
    """Write a zip whose members are stored and really encrypted with
    `password`: WinZip AES-256 (AE-2) when `aes`, else ZipCrypto. zipfile
    reads ZipCrypto but writes neither."""
    import struct
    import zlib

    pw = password.encode()
    local, central = bytearray(), bytearray()
    for name, data in members.items():
        raw = name.encode()
        crc = zlib.crc32(data)
        if aes:
            payload, method, crc = _winzip_aes256(data, pw), 99, 0
            extra = struct.pack("<HHH2sBH", 0x9901, 7, 2, b"AE", 3, 0)
        else:
            payload, method, extra = _zipcrypto(data, pw, crc), 0, b""
        offset = len(local)
        local += struct.pack(
            "<IHHHHHIIIHH", 0x04034B50, 51, 1, method, 0, 0x21, crc,
            len(payload), len(data), len(raw), len(extra),
        ) + raw + extra + payload
        central += struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 51, 51, 1, method, 0, 0x21, crc,
            len(payload), len(data), len(raw), len(extra), 0, 0, 0, 0, offset,
        ) + raw + extra
    n = len(members)
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, n, n, len(central), len(local), 0)
    path.write_bytes(bytes(local + central + end))


class InMemoryRedis:
    """The few Redis calls the app's own markers make (get, set NX/EX, delete,
    expire, incr, ttl), kept per test so one test's markers never reach the
    next. Time stands still: a key keeps the TTL it was last given."""

    def __init__(self):
        self.keys: dict[str, object] = {}
        self.ttls: dict[str, int] = {}

    def set(self, name, value, nx=False, ex=None):
        if nx and name in self.keys:
            return None
        self.keys[name] = value
        self.ttls.pop(name, None)  # a plain SET clears the TTL, as Redis does
        if ex is not None:
            self.ttls[name] = int(ex)
        return True

    def get(self, name):
        return self.keys.get(name)

    def delete(self, *names):
        for n in names:
            self.ttls.pop(n, None)
        return sum(self.keys.pop(n, None) is not None for n in names)

    def expire(self, name, seconds):
        if name not in self.keys:
            return False
        self.ttls[name] = int(seconds)
        return True

    def incr(self, name):
        self.keys[name] = int(self.keys.get(name, 0)) + 1
        return self.keys[name]

    def ttl(self, name):
        """Seconds left, -1 for a key with no TTL, -2 for no key."""
        if name not in self.keys:
            return -2
        return self.ttls.get(name, -1)


def comic_page(words: str, size=(1200, 1700)) -> Image.Image:
    """A comic page: shaded art with a speech bubble holding `words`. Two
    pages with different words are a page and its translation; one resized is
    a smaller copy."""
    im = Image.linear_gradient("L").resize(size)
    draw = ImageDraw.Draw(im)
    draw.rectangle((100, 900, 1100, 1600), fill=60, outline=0, width=6)
    draw.line((100, 900, 1100, 1600), fill=200, width=8)
    draw.ellipse((150, 200, 750, 520), fill=255, outline=0, width=4)
    draw.multiline_text((230, 290), words, fill=0, font=ImageFont.load_default(size=40))
    return im.convert("RGB")
