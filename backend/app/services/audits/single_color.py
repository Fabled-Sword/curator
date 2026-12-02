"""Single-color audit: matches images where one color dominates beyond
the threshold (within the given Euclidean RGB tolerance). The canonical
predicate for BOTH surfaces: FC-Cleanup's retroactive audit and — since
2026-07-02 — the import-side filter (Importer._single_color_hit /
SkipReason.single_color), so what the audit flags and what the import
skips can never disagree.

It is meant to catch the blank: a placeholder, an error tile, a solid fill.
Line art is the case it must not catch: a pencil doodle on white can be
well over 95% white even at full size, and a smoothing downsample blends its strokes
into the paper until it measures as blank. So the sample is taken by NEAREST
(each sampled pixel is a real pixel, strokes keep their contrast), at 256px
so thin strokes are still hit, and the default threshold is near-total
(0.995) — a few percent of ink is a drawing, not an empty image.
"""

from PIL import Image

_THUMB_SIZE = (256, 256)


def evaluate(
    pil_image,
    *,
    threshold: float,
    tolerance: int,
) -> bool:
    """True iff the fraction of pixels within `tolerance` (Euclidean RGB
    distance) of the dominant color exceeds `threshold`.

    Samples 256x256 by NEAREST (see the module docstring for why not a
    smoothing resample).
    Alpha channels are stripped; only RGB is considered. Animated images
    use frame 0 (PIL's default after Image.open without seek).
    """
    im = pil_image
    if im.mode == "RGBA":
        im = im.convert("RGB")
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if im.size != _THUMB_SIZE:
        im = im.resize(_THUMB_SIZE, Image.Resampling.NEAREST)
    pixels = list(im.getdata())
    if not pixels:
        return False
    # Normalize L-mode pixels to RGB tuples for distance math.
    if isinstance(pixels[0], int):
        pixels = [(p, p, p) for p in pixels]
    # Dominant color = mean RGB.
    n = len(pixels)
    sum_r = sum(p[0] for p in pixels)
    sum_g = sum(p[1] for p in pixels)
    sum_b = sum(p[2] for p in pixels)
    dom = (sum_r / n, sum_g / n, sum_b / n)
    tol_sq = tolerance * tolerance
    within = 0
    for r, g, b in pixels:
        dr = r - dom[0]
        dg = g - dom[1]
        db = b - dom[2]
        if dr * dr + dg * dg + db * db <= tol_sq:
            within += 1
    return (within / n) > threshold
