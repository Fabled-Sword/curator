"""Share copies (services/share_copy.py): the readable name, the size cap, the
format each source becomes, and that no metadata survives into the copy."""
import io
import random
import zipfile

from PIL import ExifTags, Image, ImageCms

from backend.app.services.share_copy import (
    ZipStream,
    content_disposition,
    open_zip,
    render_share_copy,
    share_stem,
    unique_name,
)

MB = 1_000_000


def _noise(mode: str, size: tuple[int, int], seed: int = 0) -> Image.Image:
    bands = len(mode)
    data = random.Random(seed).randbytes(size[0] * size[1] * bands)
    return Image.frombytes(mode, size, data)


def _encoded(img: Image.Image, fmt: str, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def _open(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


# ---- names -----------------------------------------------------------------

def test_name_is_artist_title_and_page():
    assert share_stem("Ann", "Sunset", 2, 77) == "Ann – Sunset – 02"


def test_a_single_picture_post_has_no_page_number():
    assert share_stem("Ann", "Sunset", None, 77) == "Ann – Sunset"


def test_an_untitled_picture_is_named_by_its_id():
    assert share_stem("Ann", None, None, 77) == "Ann – 77"
    assert share_stem(None, None, None, 77) == "77"


def test_characters_file_systems_refuse_are_removed():
    stem = share_stem('A/B', 'Part 1: "Dawn"?', 3, 1)
    assert not set('<>:"/\\|?*') & set(stem)
    assert stem == "A B – Part 1 Dawn – 03"


def test_a_long_title_is_cut_to_keep_the_name_short():
    stem = share_stem("Ann", "x" * 500, 12, 1)
    assert len(stem) <= 120
    assert stem.startswith("Ann – x") and stem.endswith(" – 12")


def test_disposition_carries_the_utf8_name_and_an_ascii_fallback():
    disp = content_disposition("Ann – 夕日 – 01.jpg")
    assert disp.startswith('attachment; filename="')
    assert "filename*=UTF-8''Ann%20%E2%80%93%20%E5%A4%95%E6%97%A5%20%E2%80%93%2001.jpg" in disp
    fallback = disp.split('filename="')[1].split('"')[0]
    assert fallback.isascii()


def test_a_name_already_in_the_zip_gets_a_number():
    taken = {"a.jpg", "a (2).jpg"}
    assert unique_name("a.jpg", taken) == "a (3).jpg"
    assert unique_name("b.jpg", taken) == "b.jpg"
    assert unique_name("noext", {"noext"}) == "noext (2)"


# ---- metadata --------------------------------------------------------------

def test_exif_xmp_and_colour_profile_are_removed():
    exif = Image.Exif()
    exif[ExifTags.Base.Model] = "Camera Model"
    exif[ExifTags.IFD.GPSInfo] = {ExifTags.GPS.GPSLatitudeRef: "N"}
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    src = _encoded(
        Image.new("RGB", (64, 48), (200, 30, 30)), "JPEG",
        exif=exif.tobytes(), icc_profile=icc, xmp=b"<x:xmpmeta>secret</x:xmpmeta>",
    )
    assert _open(src).getexif()             # the source does carry EXIF

    copy = render_share_copy(src, 10 * MB)
    assert copy is not None and copy.ext == ".jpg"
    out = _open(copy.data)
    assert len(out.getexif()) == 0
    assert "icc_profile" not in out.info
    assert "xmp" not in out.info
    assert b"secret" not in copy.data
    assert out.size == (64, 48)


def test_exif_rotation_is_applied_before_it_is_removed():
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6     # rotate 90° to display
    src = _encoded(Image.new("RGB", (40, 20), "white"), "JPEG", exif=exif.tobytes())
    out = _open(render_share_copy(src, 10 * MB).data)
    assert out.size == (20, 40)


def test_png_text_chunks_are_removed():
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("parameters", "prompt: secret")
    src = _encoded(Image.new("RGB", (32, 32), "blue"), "PNG", pnginfo=info)
    copy = render_share_copy(src, 10 * MB)
    assert copy.ext == ".png"
    assert b"secret" not in copy.data
    assert "parameters" not in _open(copy.data).info


# ---- format and size -------------------------------------------------------

def test_a_png_under_the_cap_stays_png():
    src = _encoded(Image.new("RGBA", (64, 64), (0, 0, 0, 0)), "PNG")
    copy = render_share_copy(src, 10 * MB)
    assert (copy.ext, copy.mime) == (".png", "image/png")


def test_a_png_over_the_cap_becomes_jpeg():
    src = _encoded(_noise("RGB", (400, 400)), "PNG")
    cap = len(src) // 3
    copy = render_share_copy(src, cap)
    assert (copy.ext, copy.mime) == (".jpg", "image/jpeg")
    assert len(copy.data) <= cap


def test_a_transparent_png_over_the_cap_becomes_webp_and_keeps_its_alpha():
    src = _encoded(_noise("RGBA", (400, 400)), "PNG")
    cap = len(src) // 3
    copy = render_share_copy(src, cap)
    assert (copy.ext, copy.mime) == (".webp", "image/webp")
    assert len(copy.data) <= cap
    assert _open(copy.data).mode == "RGBA"


def test_a_large_picture_is_scaled_down_until_it_fits():
    src = _encoded(_noise("RGB", (1600, 1200)), "JPEG", quality=95)
    cap = 150_000
    copy = render_share_copy(src, cap)
    assert len(copy.data) <= cap
    out = _open(copy.data)
    assert out.size[0] < 1600
    # Scaling keeps the shape of the picture.
    assert abs(out.size[0] / out.size[1] - 1600 / 1200) < 0.01


def test_an_animated_picture_is_not_rendered():
    frames = [Image.new("RGB", (16, 16), c) for c in ("red", "green", "blue")]
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:])
    assert render_share_copy(buf.getvalue(), 10 * MB) is None


def test_bytes_that_are_not_a_picture_are_not_rendered():
    assert render_share_copy(b"not an image", 10 * MB) is None


# ---- zip -------------------------------------------------------------------

def test_the_streamed_zip_opens_and_holds_each_file():
    stream = ZipStream()
    chunks = []
    with open_zip(stream) as zf:
        zf.writestr("a.jpg", b"first")
        chunks.append(stream.drain())
        zf.writestr("b.jpg", b"second")
        chunks.append(stream.drain())
    chunks.append(stream.drain())
    with zipfile.ZipFile(io.BytesIO(b"".join(chunks))) as zf:
        assert zf.namelist() == ["a.jpg", "b.jpg"]
        assert zf.read("b.jpg") == b"second"
