"""Perceptual-hash dedup helpers.

hash_size=16 -> 256-bit hash -> 64-hex-char string, which is why
`ImageRecord.phash` is String(64) (widened in migration 0098).

## Why 16, not the 8 it used to be

`hash_size=8` keeps only the top-left 8x8 block of the DCT — 64 bits
describing an image's coarse light/dark layout and nothing else. Variant
artwork that shares a composition (same pose and framing, a different
outfit / expression / overlay) collided OUTRIGHT at that size, so the
operator's near-duplicate dial could not separate variants from rescales
even at its floor: `phash_threshold=0` means "the same 64 bits", not "the
same image", and packs of 15 variants were landing as 3 records.
The original design used 16; a later move to 8 was made to fit the
old String(32) column without a migration — a schema convenience that cost
the operator artwork.

## The hash no longer decides a merge on its own

Dropping a file or superseding one is destructive, so `find_similar` now
runs three gates, cheapest first:

  1. Hamming distance within the operator's `phash_threshold` — the cheap
     indexed pre-filter that PROPOSES candidates.
  2. Aspect ratio within ASPECT_TOL. A crop or a re-canvas is not a
     rescale; the video near-dup path tests the same ratio
     (`video_aspect_matches`).
  3. A pixel-level confirm on the candidate's actual file, supplied by the
     caller (the importer opens the files with `prints_path` and compares
     them with `same_picture`): a 64 px fingerprint for the picture as a
     whole, then the detail measurements for a change in one region, such
     as the lettering of a translated page or a changed face. An animation and a still are never
     the same picture, however alike the animation's first frame is.

Because the confirm is what ACCEPTS a match, the threshold can stay
generous enough to tolerate a re-encode without putting variants at risk.

Every gate fails CLOSED: unknown dimensions, an unreadable candidate, a
hash that won't parse — all mean "not a duplicate". The two failure
directions are not symmetrical. Too strict keeps a redundant lower-res copy,
which the operator can see and delete; too loose deletes artwork that only
a re-walk of the source can bring back.
"""

from typing import NamedTuple

import imagehash
from PIL import Image, ImageChops, ImageFilter, ImageStat

HASH_SIZE = 16

# Gate 2, shared with the video near-duplicate check — a rescale preserves
# aspect ratio to within rounding, so this only has to absorb off-by-one
# pixel dimensions.
ASPECT_TOL = 0.02

# Gate 3. Both images are reduced to one FINGERPRINT_SIZE-square grayscale
# thumbnail and compared directly, which is the question actually being
# asked: "are these the same picture at different resolutions?"
#
# Two criteria, because they catch different things. MEAN absolute
# difference catches a global change (a recolour, a filter, a different
# shading pass) that leaves the composition intact. The CHANGED-PIXEL
# fraction catches a LOCAL one — an added overlay, a different expression,
# an alternate outfit on part of the figure — which a mean over 4096 pixels
# would otherwise dilute into noise.
#
# Tuned to fail closed (see the module docstring). A true rescale lands near
# zero on both; these ceilings sit well above that and well below a variant.
FINGERPRINT_SIZE = 64
FINGERPRINT_MAX_MEAN_DIFF = 6.0
FINGERPRINT_CHANGED_LEVEL = 64
FINGERPRINT_MAX_CHANGED_FRACTION = 0.02

# The fingerprint cannot see lettering: at 64 px a speech bubble's words blur
# to the same grey in any language, so a page and its translation pass gate 3
# as one picture at two sizes. The detail measurement compares the two
# pictures again at up to DETAIL_SIDE px on the long side (the smaller
# picture's own size when that is less, since enlarging it would blur its
# edges and read as a difference), cut into DETAIL_TILE-px squares. A rescale
# differs a little in every square; a translated page differs a lot in the
# squares that hold its words. So the measurement is the mean difference of
# the most different square. Both sides are softened by DETAIL_BLUR px first,
# so that resampling and JPEG noise on a sharp edge do not count as a change.
DETAIL_SIDE = 1024
DETAIL_TILE = 32
DETAIL_BLUR = 1.0
# The most a square may differ for two files to be one picture. Measured on a
# library's own copy groups (backend/app/scripts/dedup_calibrate.py): a page
# against a rescale of it (5314×8000 against 1196×1800, 620×827 against
# 525×700) landed at 0–9; a page against its translation at 34–88, though the
# fingerprint matched every one of those pairs; same-size copies that differ
# in any visible way at 11 and over.
DETAIL_MAX_TILE_DIFF = 10.0
# A small edit in a large picture (a changed face, one altered detail) can
# cover only part of one 32 px square once the picture is read at
# DETAIL_SIDE, and averages out below DETAIL_MAX_TILE_DIFF. So the same
# difference is also cut into DETAIL_SPOT_TILE squares, and the spot
# measurement is how far the most different one stands above the square at
# DETAIL_SPOT_PERCENTILE. A rescale's or re-encode's difference is spread
# over the whole picture, so its worst square stays close to the others; an
# edit stands out alone. Measured on 871 near copies import had dropped: 687
# rescales (two sizes of one picture) landed at 0–10, and four variants
# checked by eye at 15–24. Same-size pairs that differ in one spot (a page
# re-posted with a small change) landed at 12–22.
DETAIL_SPOT_TILE = 16
DETAIL_SPOT_PERCENTILE = 0.99
DETAIL_MAX_SPOT = 12.0


def _seek_first_frame(pil_image) -> None:
    """Animated images (multi-frame WebP/GIF/APNG) are hashed and
    fingerprinted on frame 0 — the conventional choice for animated
    content, and the one that keeps PIL from iterating every frame."""
    if getattr(pil_image, "is_animated", False):
        try:
            pil_image.seek(0)
        except Exception:
            pass


def hash_bits(hex_str: str | None) -> int | None:
    """A stored pHash hex string as an integer, or None if it is missing or
    unparseable. Fails CLOSED, like every other gate in this module.

    Parsed to an int rather than an imagehash object because the caller that
    needs this compares one image against many: `int.bit_count()` on an XOR is
    a machine instruction, where rebuilding a 16x16 boolean array per
    comparison is not.
    """
    if not hex_str:
        return None
    try:
        return int(hex_str, 16)
    except (TypeError, ValueError):
        return None


def hamming(a: int | None, b: int | None) -> int | None:
    """Bits differing between two parsed hashes, or None if either is absent.

    Out of 256 at HASH_SIZE 16.
    """
    if a is None or b is None:
        return None
    return (a ^ b).bit_count()


def compute_phash(pil_image) -> str | None:
    """Perceptual hash of an opened PIL image, as a hex string. None on any
    failure (videos/unreadable/non-image).

    Frame 0 for animated images: without the seek, PIL operations
    downstream of imagehash.phash (convert("L"), resize) can iterate all
    frames and blow past Celery's hard time limit on large animations
    (animated WebPs).
    """
    try:
        _seek_first_frame(pil_image)
        return str(imagehash.phash(pil_image, hash_size=HASH_SIZE))
    except Exception:
        return None


def fingerprint(pil_image):
    """A small grayscale thumbnail of an opened PIL image, for gate 3.

    Returns a detached PIL image (so the caller may close the original) or
    None on any failure. PIL-only on purpose: numpy is an imagehash
    transitive dependency, not a declared one for this path.
    """
    try:
        _seek_first_frame(pil_image)
        return pil_image.convert("L").resize(
            (FINGERPRINT_SIZE, FINGERPRINT_SIZE), Image.LANCZOS
        )
    except Exception:
        return None


def detail_print(pil_image):
    """An opened PIL image in grayscale at up to DETAIL_SIDE px on its long
    side, never enlarged, for `detail_diff`. A detached image, or None on any
    failure."""
    try:
        _seek_first_frame(pil_image)
        small = pil_image.convert("L")
        small.thumbnail((DETAIL_SIDE, DETAIL_SIDE), Image.LANCZOS)
        return small
    except Exception:
        return None


def _difference(a, b) -> Image.Image:
    """The per-pixel difference of two detail prints, after the larger is
    brought to the smaller's size and both are softened by DETAIL_BLUR."""
    if a.size[0] * a.size[1] > b.size[0] * b.size[1]:
        a, b = b, a
    b = b.resize(a.size, Image.LANCZOS)
    soften = ImageFilter.GaussianBlur(DETAIL_BLUR)
    return ImageChops.difference(a.filter(soften), b.filter(soften))


def _squares(diff: Image.Image, tile: int) -> Image.Image:
    """`diff` cut into `tile`-px squares: BOX resampling averages each block
    of pixels into one, so every pixel of the result is one square's mean
    difference."""
    cols = max(1, diff.size[0] // tile)
    rows = max(1, diff.size[1] // tile)
    return diff.resize((cols, rows), Image.BOX)


def _worst(squares: Image.Image) -> float:
    return float(squares.getextrema()[1])


def _spot(squares: Image.Image) -> float:
    """How far the most different square stands above the square at
    DETAIL_SPOT_PERCENTILE of them."""
    counts = squares.histogram()
    rank = min(sum(counts) - 1, int(sum(counts) * DETAIL_SPOT_PERCENTILE))
    seen = 0
    for level, count in enumerate(counts):
        seen += count
        if seen > rank:
            return _worst(squares) - level
    return 0.0


def detail_diff(a, b) -> float | None:
    """The mean absolute difference (0–255) of the most different
    DETAIL_TILE square between two detail prints. None if either is missing
    or the comparison fails.

    Lettering in another language lands high on this, where the whole-picture
    fingerprint averages it away; a rescale of the same picture lands low."""
    if a is None or b is None:
        return None
    try:
        return _worst(_squares(_difference(a, b), DETAIL_TILE))
    except Exception:
        return None


def detail_spot(a, b) -> float | None:
    """How far the most different DETAIL_SPOT_TILE square between two detail
    prints stands above nearly all the others (see DETAIL_MAX_SPOT). None if
    either is missing or the comparison fails.

    A small edit, such as a changed face in a large picture, lands high on
    this, where a 32 px square averages it away; a rescale, whose difference
    is spread over the whole picture, lands low."""
    if a is None or b is None:
        return None
    try:
        return _spot(_squares(_difference(a, b), DETAIL_SPOT_TILE))
    except Exception:
        return None


class Prints(NamedTuple):
    """What gate 3 compares of one picture: its fingerprint and its detail
    print, made from one read of the file, and whether the file is an
    animation. Both prints of an animation are of its first frame."""

    fingerprint: Image.Image
    detail: Image.Image
    animated: bool = False


def prints(pil_image) -> Prints | None:
    """Gate 3's prints of an opened PIL image, or None if either cannot be
    made."""
    fp, detail = fingerprint(pil_image), detail_print(pil_image)
    if fp is None or detail is None:
        return None
    return Prints(fp, detail, bool(getattr(pil_image, "is_animated", False)))


def prints_path(path) -> Prints | None:
    """`prints` for a file on disk; None if it cannot be read."""
    try:
        with Image.open(path) as im:
            return prints(im)
    except Exception:
        return None


def same_picture(a: Prints | None, b: Prints | None) -> bool:
    """Gate 3: True when two files are one picture, at the same size or
    another: both are stills or both are animations, the fingerprints match,
    no DETAIL_TILE square differs by more than DETAIL_MAX_TILE_DIFF, and no
    DETAIL_SPOT_TILE square stands out from the rest by more than
    DETAIL_MAX_SPOT. False on any failure.

    The prints of an animation are of its first frame, which is often a
    still the artist also posted on its own, so an animation and a still are
    never the same picture: either side would lose the other."""
    if a is None or b is None:
        return False
    if a.animated != b.animated:
        return False
    if not fingerprints_match(a.fingerprint, b.fingerprint):
        return False
    try:
        diff = _difference(a.detail, b.detail)
        return (
            _worst(_squares(diff, DETAIL_TILE)) <= DETAIL_MAX_TILE_DIFF
            and _spot(_squares(diff, DETAIL_SPOT_TILE)) <= DETAIL_MAX_SPOT
        )
    except Exception:
        return False


def fingerprint_diff(
    a, b, *, changed_level: int = FINGERPRINT_CHANGED_LEVEL,
) -> tuple[float, float] | None:
    """(mean absolute difference, fraction of pixels past `changed_level`) for
    two fingerprints. None if either is missing or the comparison fails.

    This is the MEASUREMENT behind `fingerprints_match`, split out so the
    calibration report (scripts/phash_gate_report.py) can show how far a pair
    sat from the limits instead of only which side of them it fell on. The
    constants were chosen without a real-library sample; the numbers this
    returns are what moves them.
    """
    if a is None or b is None:
        return None
    try:
        diff = ImageChops.difference(a, b)
        hist = diff.histogram()
        total = sum(hist)
        if not total:
            return None
        return (ImageStat.Stat(diff).mean[0], sum(hist[changed_level:]) / total)
    except Exception:
        return None


def fingerprints_match(
    a, b,
    *,
    max_mean_diff: float = FINGERPRINT_MAX_MEAN_DIFF,
    changed_level: int = FINGERPRINT_CHANGED_LEVEL,
    max_changed_fraction: float = FINGERPRINT_MAX_CHANGED_FRACTION,
) -> bool:
    """True when two fingerprints are the same picture: no large global
    drift AND no meaningful local region that differs. False on any
    failure."""
    measured = fingerprint_diff(a, b, changed_level=changed_level)
    if measured is None:
        return False
    mean, changed_fraction = measured
    return mean <= max_mean_diff and changed_fraction <= max_changed_fraction


def aspect_matches(
    width: int | None, height: int | None,
    cand_width: int | None, cand_height: int | None,
    *, tol: float = ASPECT_TOL,
) -> bool:
    """Gate 2. False when either side's dimensions are unknown — an
    unmeasurable candidate is not a proven duplicate."""
    if not width or not height or not cand_width or not cand_height:
        return False
    a, b = width / height, cand_width / cand_height
    if a <= 0 or b <= 0:
        return False
    return abs(a - b) / max(a, b) <= tol


def video_aspect_matches(
    width: int | None, height: int | None,
    cand_width: int | None, cand_height: int | None,
) -> bool:
    """The video near-duplicate aspect check: two (width, height) pairs share an
    aspect ratio within ASPECT_TOL. Unlike `aspect_matches`, unknown dimensions
    don't block a match, because a video's identity rests on its duration."""
    if not (width and height and cand_width and cand_height):
        return True
    return abs((width / height) - (cand_width / cand_height)) <= ASPECT_TOL


def find_similar(
    phash_hex: str,
    width: int,
    height: int,
    candidates: list[tuple[str, int, int, int]],
    threshold: int,
    *,
    confirm=None,
) -> tuple[str, int | None]:
    """candidates: (phash_hex, width, height, image_id). Returns one of
    ("none", None) / ("larger_exists", id) / ("smaller_exists", id).
    First candidate to pass EVERY gate wins (candidate order).

    `confirm` is gate 3: an optional callable(image_id) -> bool, called only
    for a candidate that already passed the hash and aspect gates, and
    expected to compare the two files' pixels. A rejected candidate does not
    end the search — the loop moves on, so a false pre-filter hit cannot
    mask a real duplicate further down the list. Omitting it leaves the
    hash+aspect behaviour, which is what the unit tests exercise.

    The hash gate runs once per library image for every imported file, so it
    compares parsed integers (`hash_bits` / `hamming`): about 45 ms across an
    85k-image library, where an imagehash object per candidate costs 5 s.
    """
    new_bits = hash_bits(phash_hex)
    if new_bits is None:
        return ("none", None)
    for cand_hex, cw, ch, cid in candidates:
        # A hash of another width (a 64-bit one left over from before
        # migration 0098's re-hash) cannot be compared to a 256-bit one, and
        # skipping it degrades to "no dedup yet" rather than to a wrong merge.
        if not cand_hex or len(cand_hex) != len(phash_hex):
            continue
        dist = hamming(new_bits, hash_bits(cand_hex))
        if dist is None or dist > threshold:
            continue
        if not aspect_matches(width, height, cw, ch):
            continue
        if confirm is not None and not confirm(cid):
            continue
        if cw >= width and ch >= height:
            return ("larger_exists", cid)
        if width > cw or height > ch:
            return ("smaller_exists", cid)
    return ("none", None)
