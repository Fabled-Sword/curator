"""Tests for the single-color audit rule.

The rule downsamples + measures the fraction of pixels within `tolerance`
(Euclidean RGB distance) of the dominant color. Matches if that fraction
exceeds `threshold`. Single-color content is typically uploaded by
mistake (placeholder/error/preview images) and should be flagged.
"""

from PIL import Image

from backend.app.services.audits import single_color


def test_single_color_evaluate_true_for_uniform_image():
    im = Image.new("RGB", (50, 50), (128, 64, 200))
    assert single_color.evaluate(im, threshold=0.9, tolerance=10) is True


def test_single_color_evaluate_false_for_diverse_image():
    # Half black, half white — no single color dominates.
    im = Image.new("RGB", (50, 50), (0, 0, 0))
    for x in range(25):
        for y in range(50):
            im.putpixel((x, y), (255, 255, 255))
    assert single_color.evaluate(im, threshold=0.9, tolerance=10) is False


def test_single_color_evaluate_respects_tolerance_widening():
    # Gradient image: pixels span 0..50 in R channel. Tight tolerance
    # rejects (no concentration), wide tolerance accepts (all near 25).
    im = Image.new("RGB", (50, 50), (0, 0, 0))
    for x in range(50):
        for y in range(50):
            im.putpixel((x, y), (x, 0, 0))
    assert single_color.evaluate(im, threshold=0.9, tolerance=5) is False
    assert single_color.evaluate(im, threshold=0.9, tolerance=50) is True


def test_single_color_evaluate_handles_rgba_input():
    # Alpha channel should be ignored — only RGB matters for the rule.
    im = Image.new("RGBA", (50, 50), (100, 100, 100, 128))
    assert single_color.evaluate(im, threshold=0.9, tolerance=10) is True


# -- line art is a drawing, not a blank ---------------------------------

_T = 0.995  # the default since alembic 0116
_TOL = 30


def _doodle(size=(1500, 2000), lines=12):
    """Pencil line art on white: a few thin dark strokes plus faint
    construction lines — a couple of percent ink, the rest paper."""
    from PIL import ImageDraw

    im = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(im)
    w, h = size
    for i in range(lines):
        x = (i + 1) * w // (lines + 1)
        draw.line([(x, 0), (w - x, h)], fill=(70, 60, 60), width=3)
        draw.line([(0, (i + 1) * h // (lines + 1)), (w, h - x)], fill=(235, 235, 235), width=2)
    return im


def test_line_art_on_white_is_not_single_color():
    """Five of Wrenfield's Discord doodles were skipped as blank: a smoothing
    64px thumbnail blended the strokes into the paper."""
    assert single_color.evaluate(_doodle(), threshold=_T, tolerance=_TOL) is False


def test_a_blank_page_with_a_small_mark_is_still_single_color():
    from PIL import ImageDraw

    im = Image.new("RGB", (1000, 1000), (250, 250, 250))
    ImageDraw.Draw(im).rectangle([480, 480, 520, 520], fill=(40, 40, 40))
    assert single_color.evaluate(im, threshold=_T, tolerance=_TOL) is True


def test_a_noisy_solid_fill_is_still_single_color():
    """JPEG noise on a placeholder stays inside the tolerance."""
    im = Image.new("RGB", (600, 600), (30, 90, 160))
    for i in range(0, 600 * 600, 7):
        x, y = i % 600, i // 600
        d = (i % 21) - 10
        im.putpixel((x, y), (30 + d, 90 + d, 160 + d))
    assert single_color.evaluate(im, threshold=_T, tolerance=_TOL) is True
