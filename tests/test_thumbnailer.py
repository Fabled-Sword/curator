"""Image-thumbnailer smoke tests. Video tests are not included here because
they require a real ffmpeg + a real video on disk.
"""

from pathlib import Path

import pytest
from PIL import Image

from backend.app.services.thumbnailer import (
    THUMB_MAX_PX,
    Thumbnailer,
    thumbnail_path_for,
)


@pytest.fixture
def thumbnailer(tmp_path):
    return Thumbnailer(thumbs_dir=tmp_path / "thumbs")


def _make_image(path: Path, size: tuple[int, int], mode: str = "RGB"):
    im = Image.new(mode, size, color=(200, 100, 50, 255) if mode == "RGBA" else (200, 100, 50))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


def test_thumbnail_path_for_jpeg():
    p = thumbnail_path_for("abcdef" + "0" * 58, alpha=False, root=Path("/config/thumbs"))
    assert p == Path("/config/thumbs/abc/" + "abcdef" + "0" * 58 + ".jpg")


def test_thumbnail_path_for_png():
    p = thumbnail_path_for("abcdef" + "0" * 58, alpha=True, root=Path("/config/thumbs"))
    assert p.suffix == ".png"


def test_generate_thumbnail_rgb(thumbnailer, tmp_path):
    src = tmp_path / "src.jpg"
    _make_image(src, (1600, 1200), mode="RGB")
    sha = "deadbeef" + "0" * 56
    result = thumbnailer.generate_image_thumbnail(src, sha)
    assert result.mime == "image/jpeg"
    assert result.path.suffix == ".jpg"
    assert result.path.exists()
    assert max(result.width, result.height) == THUMB_MAX_PX


def test_generate_thumbnail_rgba_preserves_alpha(thumbnailer, tmp_path):
    src = tmp_path / "src.png"
    _make_image(src, (1200, 800), mode="RGBA")
    sha = "feedface" + "0" * 56
    result = thumbnailer.generate_image_thumbnail(src, sha)
    assert result.mime == "image/png"
    assert result.path.suffix == ".png"


def test_generate_thumbnail_tall_image(thumbnailer, tmp_path):
    src = tmp_path / "src.jpg"
    _make_image(src, (200, 2000), mode="RGB")
    sha = "cafef00d" + "0" * 56
    result = thumbnailer.generate_image_thumbnail(src, sha)
    assert result.height == THUMB_MAX_PX
    # tall image: width scales down proportionally
    assert result.width < THUMB_MAX_PX
