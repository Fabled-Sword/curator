"""Encrypted archives: finding the password in the post's text, and
extracting with it (WinZip AES and ZipCrypto zips, encrypted 7z)."""

from pathlib import Path

import py7zr

from backend.app.services.archive_extractor import extract_archive, opens_with
from backend.app.services.archive_password import find_password, password_candidates
from tests.doubles import write_encrypted_zip

# libarchive's test_read_format_zip_winzip_aes256.zip (BSD-2-Clause): made by
# WinZip, AES-256 over deflate, password "password", one member README of
# 6818 bytes. A file no code in this repo wrote, so the reader is checked
# against the format as other tools write it.
WINZIP_MADE = Path(__file__).parent / "fixtures" / "winzip_aes256.zip"

PICS = {"01.jpg": b"\xff\xd8" + b"A" * 3000, "02.jpg": b"\xff\xd8" + b"B" * 5000}


def _read(members):
    return {Path(name).name: p.read_bytes() for name, p in members}


def test_the_words_after_a_password_label_are_candidates():
    assert "hunter2" in password_candidates("<p>Password: <b>hunter2</b></p>")
    assert "さくら123" in password_candidates("パスワード：さくら123\n次の行")
    assert "blue sky" in password_candidates("the pw is 「blue sky」 enjoy")
    assert "k3y" in password_candidates("Pass → k3y.")
    assert password_candidates("Thanks for your support!", None, "") == []


def test_the_password_written_in_the_post_opens_its_archive(tmp_path):
    z = tmp_path / "pack.zip"
    write_encrypted_zip(z, PICS, "k3y-2026", aes=True)
    texts = ["New pack!", "<p>pass: not-this</p><p>Password: k3y-2026</p>"]
    assert find_password(z, texts) == "k3y-2026"
    assert find_password(z, ["Password: wrong-one"]) is None
    assert find_password(z, [None]) is None


def test_a_password_the_downloader_recorded_opens_the_archive(tmp_path):
    """A sidecar's `passwords` list holds the password as written, with no
    label for the text search to find."""
    z = tmp_path / "pack.zip"
    write_encrypted_zip(z, PICS, "k3y 2026!", aes=True)
    assert find_password(z, ["New pack!"]) is None
    assert find_password(z, ["New pack!"], given=("nope", "k3y 2026!")) == "k3y 2026!"


def test_a_winzip_aes_zip_extracts_with_its_password(tmp_path):
    z = tmp_path / "pack.zip"
    write_encrypted_zip(z, PICS, "k3y-2026", aes=True)
    assert opens_with(z, "k3y-2026") and not opens_with(z, "k3y-2025")
    with extract_archive(z, password="k3y-2026") as members:
        assert _read(members) == PICS
    with extract_archive(z, password="k3y-2025") as members:
        assert members == []
    with extract_archive(z) as members:
        assert members == []


def test_a_zipcrypto_zip_extracts_with_its_password(tmp_path):
    z = tmp_path / "pack.zip"
    write_encrypted_zip(z, PICS, "k3y-2026", aes=False)
    assert opens_with(z, "k3y-2026") and not opens_with(z, "k3y-2025")
    with extract_archive(z, password="k3y-2026") as members:
        assert _read(members) == PICS


def test_an_aes_zip_made_by_winzip_extracts_with_its_password():
    assert opens_with(WINZIP_MADE, "password")
    assert not opens_with(WINZIP_MADE, "invalid_pass")
    with extract_archive(WINZIP_MADE, password="password") as members:
        got = _read(members)
    assert len(got["README"]) == 6818
    assert got["README"].startswith(b"README for libarchive")


def test_a_damaged_aes_member_is_left_out_and_the_rest_extracted(tmp_path):
    """Its authentication code no longer matches, so it never reaches the
    library half-decrypted."""
    z = tmp_path / "pack.zip"
    write_encrypted_zip(z, PICS, "k3y-2026", aes=True)
    data = bytearray(z.read_bytes())
    data[data.find(b"02.jpg") + 6 + 11 + 16 + 2 + 100] ^= 0xFF  # inside 02's ciphertext
    z.write_bytes(bytes(data))
    with extract_archive(z, password="k3y-2026") as members:
        assert _read(members) == {"01.jpg": PICS["01.jpg"]}


def test_an_encrypted_7z_extracts_with_its_password(tmp_path):
    z = tmp_path / "pack.7z"
    with py7zr.SevenZipFile(z, "w", password="k3y-2026", header_encryption=True) as zf:
        for name, data in PICS.items():
            zf.writestr(data, name)
    assert opens_with(z, "k3y-2026") and not opens_with(z, "k3y-2025")
    with extract_archive(z, password="k3y-2026") as members:
        assert _read(members) == PICS
