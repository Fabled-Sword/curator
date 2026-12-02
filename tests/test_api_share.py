"""Save for sharing over HTTP: /api/gallery/image/<id>/share names and sends one
share copy, /api/gallery/share.zip sends several as one zip."""
import io
import zipfile
from urllib.parse import quote

import pytest
from PIL import Image

from backend.app.models import Artist, ImageRecord, Post

pytestmark = pytest.mark.integration


def _jpeg(path, color):
    Image.new("RGB", (32, 24), color).save(path, "JPEG")
    return path


async def _seed(db, tmp_path):
    """Two pictures in one post by Ann, titled Sunset, and one video."""
    artist = Artist(name="Ann", slug="ann")
    db.add(artist)
    await db.flush()
    post = Post(artist_id=artist.id, external_post_id="p1", post_title="Sunset")
    db.add(post)
    await db.flush()
    records = []
    for i, color in enumerate(("red", "blue")):
        path = _jpeg(tmp_path / f"{i}__abc.jpg", color)
        records.append(ImageRecord(
            path=str(path), sha256=f"s{i:063d}", size_bytes=path.stat().st_size,
            mime="image/jpeg", width=32, height=24, origin="imported_filesystem",
            integrity_status="unknown", artist_id=artist.id, primary_post_id=post.id,
        ))
    video = tmp_path / "clip__abc.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42video-bytes")
    records.append(ImageRecord(
        path=str(video), sha256="v" + "0" * 63, size_bytes=video.stat().st_size,
        mime="video/mp4", origin="imported_filesystem", integrity_status="unknown",
        artist_id=artist.id,
    ))
    db.add_all(records)
    await db.flush()
    await db.commit()
    return records


@pytest.mark.asyncio
async def test_share_copy_is_named_after_artist_title_and_page(client, db, tmp_path):
    _first, second, _video = await _seed(db, tmp_path)

    resp = await client.get(f"/api/gallery/image/{second.id}/share")
    assert resp.status_code == 200
    assert resp.mimetype == "image/jpeg"
    disp = resp.headers["Content-Disposition"]
    assert disp.startswith("attachment;")
    assert f"filename*=UTF-8''{quote('Ann – Sunset – 02.jpg')}" in disp
    out = Image.open(io.BytesIO(await resp.get_data()))
    assert out.size == (32, 24)


@pytest.mark.asyncio
async def test_a_video_is_sent_as_it_is_under_the_readable_name(client, db, tmp_path):
    *_pictures, video = await _seed(db, tmp_path)

    resp = await client.get(f"/api/gallery/image/{video.id}/share")
    assert resp.status_code == 200
    assert await resp.get_data() == b"\x00\x00\x00\x18ftypmp42video-bytes"
    assert quote(f"Ann – {video.id}.mp4") in resp.headers["Content-Disposition"]


@pytest.mark.asyncio
async def test_share_copy_of_an_unknown_picture_is_404(client):
    resp = await client.get("/api/gallery/image/999999/share")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_share_zip_holds_each_copy_in_the_order_asked(client, db, tmp_path):
    first, second, _video = await _seed(db, tmp_path)

    resp = await client.get(f"/api/gallery/share.zip?ids={second.id},{first.id}")
    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    with zipfile.ZipFile(io.BytesIO(await resp.get_data())) as zf:
        assert zf.namelist() == ["Ann – Sunset – 02.jpg", "Ann – Sunset – 01.jpg"]


@pytest.mark.asyncio
async def test_share_zip_leaves_out_a_picture_whose_file_is_gone(client, db, tmp_path):
    first, second, _video = await _seed(db, tmp_path)
    (tmp_path / "1__abc.jpg").unlink()

    resp = await client.get(f"/api/gallery/share.zip?ids={first.id},{second.id}")
    with zipfile.ZipFile(io.BytesIO(await resp.get_data())) as zf:
        assert zf.namelist() == ["Ann – Sunset – 01.jpg"]


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", ["", "1,x", ",".join(str(i) for i in range(1, 102))])
async def test_share_zip_refuses_a_bad_id_list(client, ids):
    resp = await client.get(f"/api/gallery/share.zip?ids={ids}")
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_share_size_cap_is_a_setting(client):
    resp = await client.patch("/api/settings/import", json={"share_max_mb": 25})
    assert resp.status_code == 200
    assert (await resp.get_json())["share_max_mb"] == 25
    resp = await client.patch("/api/settings/import", json={"share_max_mb": 0})
    assert resp.status_code == 400
    # The settings row outlives the test; put the default back.
    await client.patch("/api/settings/import", json={"share_max_mb": 10})
