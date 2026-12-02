"""ComicInfo.xml read as a sidecar-shaped record."""

import zipfile

from backend.app.utils.comicinfo import as_record, read_comicinfo
from backend.app.utils.sidecar import parse_sidecar

_XML = b"""<?xml version="1.0"?>
<ComicInfo>
  <Series>Night Market</Series><Number>4</Number>
  <Summary>The fourth chapter.</Summary>
  <Year>2023</Year><Month>11</Month>
  <Writer>Erin Story</Writer><Penciller>Frank Ink, Gil Tone</Penciller>
  <Web>https://example.test/night-market/4 https://mirror.test/4</Web>
</ComicInfo>"""


def _cbz(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def test_a_cbz_record_reads_like_a_sidecar(tmp_path):
    record = read_comicinfo(_cbz(tmp_path / "ch4.cbz", {"ComicInfo.xml": _XML, "01.jpg": b"x"}))

    sd = parse_sidecar(record)
    assert sd.post_title == "Night Market #4"
    assert sd.description == "The fourth chapter."
    assert sd.post_url == "https://example.test/night-market/4"
    assert sd.post_date.date().isoformat() == "2023-11-01"
    assert record["artist"] == "Frank Ink"          # the penciller, first named
    assert record["comicinfo"]["Writer"] == "Erin Story"


def test_a_comicinfo_in_a_subfolder_is_found(tmp_path):
    arc = _cbz(tmp_path / "ch.zip", {"book/ComicInfo.xml": _XML})
    assert read_comicinfo(arc)["title"] == "Night Market #4"


def test_no_comicinfo_is_no_record(tmp_path):
    assert read_comicinfo(_cbz(tmp_path / "plain.cbz", {"01.jpg": b"x"})) is None
    (tmp_path / "pics.rar").write_bytes(b"Rar!\x1a\x07\x00")
    assert read_comicinfo(tmp_path / "pics.rar") is None


def test_broken_or_entity_laden_xml_is_no_record(tmp_path):
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ComicInfo><Title>&a;</Title></ComicInfo>'
    assert read_comicinfo(_cbz(tmp_path / "bomb.cbz", {"ComicInfo.xml": bomb})) is None
    assert read_comicinfo(_cbz(tmp_path / "bad.cbz", {"ComicInfo.xml": b"<ComicInfo><Title>"})) is None


def test_an_impossible_date_is_left_out():
    assert "date" not in as_record({"Year": "2023", "Month": "13"})
    assert "date" not in as_record({"Year": "soon"})
