"""ComicInfo.xml: the metadata a comic archive carries inside itself.

A `.cbz` or `.zip` saved by a comic tool often holds a `ComicInfo.xml` (the
format Komga, Kavita and Mihon read) naming its title, creators, summary,
date and web page. Curator reads it as the archive's record when no sidecar
sits beside the archive, so the pictures inside arrive with their artist and
the archive's title, text and link.

The record comes back in the same shape as a gallery-dl sidecar, so one
parser (`parse_sidecar`) reads both.
"""

import logging
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

log = logging.getLogger(__name__)

# Archive types a ComicInfo.xml is read from. Both are zips; a `.cbz` is a zip
# by another name.
COMICINFO_SUFFIXES = frozenset({".cbz", ".zip"})

# A ComicInfo.xml is a few kilobytes. Anything far larger is not one.
_MAX_BYTES = 1 << 20

# The creator fields, most likely to name the artist first. Each may list
# several people, comma-separated; the first is taken.
_CREATOR_FIELDS = ("Penciller", "Writer", "CoverArtist", "Inker", "Colorist", "Letterer")


def _member(zf: zipfile.ZipFile) -> zipfile.ZipInfo | None:
    """The archive's ComicInfo.xml, preferring one at the top level."""
    found = [zi for zi in zf.infolist()
             if not zi.is_dir() and Path(zi.filename).name.lower() == "comicinfo.xml"]
    found.sort(key=lambda zi: zi.filename.count("/"))
    return found[0] if found else None


def _fields(xml: bytes) -> dict[str, str]:
    """Each top-level element's text, by tag name. A document declaring a
    DOCTYPE or entities is refused rather than expanded."""
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("ComicInfo.xml declares a DOCTYPE")
    root = ET.fromstring(xml)
    fields = {}
    for el in root:
        tag = el.tag.rsplit("}", 1)[-1]
        if el.text and el.text.strip():
            fields[tag] = el.text.strip()
    return fields


def _date(fields: dict[str, str]) -> str | None:
    try:
        year = int(fields["Year"])
        month = int(fields.get("Month") or 1)
        day = int(fields.get("Day") or 1)
    except (KeyError, ValueError):
        return None
    if not (1 <= month <= 12 and 1 <= day <= 31 and 1 <= year <= 9999):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def as_record(fields: dict[str, str]) -> dict:
    """ComicInfo fields as a gallery-dl-shaped record. Keys with no value are
    left out. The fields themselves are kept under `comicinfo`."""
    record: dict = {"comicinfo": fields}
    title = fields.get("Title")
    if not title and fields.get("Series"):
        number = fields.get("Number")
        title = f"{fields['Series']} #{number}" if number else fields["Series"]
    if title:
        record["title"] = title
    if fields.get("Summary"):
        record["description"] = fields["Summary"]
    if (date := _date(fields)) is not None:
        record["date"] = date
    if fields.get("Web"):
        record["url"] = fields["Web"].split()[0]
    for name in _CREATOR_FIELDS:
        first = (fields.get(name) or "").split(",")[0].strip()
        if first:
            record["artist"] = first
            break
    return record


def read_comicinfo(archive: Path) -> dict | None:
    """The ComicInfo.xml inside `archive` as a sidecar-shaped record, or None
    when the archive is not a zip, holds none, or it can't be read (an
    encrypted member, broken XML)."""
    if archive.suffix.lower() not in COMICINFO_SUFFIXES:
        return None
    try:
        with zipfile.ZipFile(archive) as zf:
            zi = _member(zf)
            if zi is None or zi.file_size > _MAX_BYTES:
                return None
            with zf.open(zi) as fh:
                xml = fh.read(_MAX_BYTES + 1)
        return as_record(_fields(xml))
    except Exception as exc:  # noqa: BLE001 — an unreadable ComicInfo is no record
        log.info("ComicInfo.xml in %s not read: %s", archive.name, exc)
        return None
