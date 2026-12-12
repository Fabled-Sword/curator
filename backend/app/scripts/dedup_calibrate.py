"""Measure the near-duplicate check on the library's own copy groups, to see
where the detail limit has to sit. Read-only: it opens image files and reads
the database, and writes nothing.

    python -m backend.app.scripts.dedup_calibrate --artist 12
    python -m backend.app.scripts.dedup_calibrate --artist 12 --artist 40 --limit 400

The gallery's grouping (image_variant) links each copy of a picture that an
artist posted again to its group's lead. For each such pair this prints:
both pictures' sizes and languages, the perceptual-hash distance, the
whole-picture fingerprint's verdict (what import uses today), and the detail
measurement (utils/phash.detail_diff), and what import decides now (same
picture: merge, or keep both; see utils/phash.same_picture). A pair whose
languages differ is a
translation, which import must keep. A pair in one language is usually the
same page at another size, which import should merge. The summary at the end
shows how far apart the two kinds sit on the detail measurement.

A page's language is its text's language as Interpreter detected it, when
that detection is trusted, else the one its post's title declares.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from ..models import ImageRecord, ImageVariant, ImportSettings, PictureText, Post
from ..services import interpreter_client as ic
from ..services import language_context as lc
from ..services.ml.picture_text import reading_in_use
from ..tasks._sync_engine import sync_session_factory
from ..utils.phash import (
    DETAIL_MAX_TILE_DIFF,
    detail_diff,
    fingerprints_match,
    hamming,
    hash_bits,
    prints_path,
    same_picture,
)


def _languages(session, ids: set[int]) -> dict[int, str | None]:
    cfg = ImportSettings.load_sync(session)
    rows = session.execute(
        select(
            ImageRecord.id, PictureText.language, PictureText.language_confidence,
            PictureText.language_chars, Post.post_title,
        ).select_from(ImageRecord).outerjoin(PictureText, and_(
            PictureText.image_record_id == ImageRecord.id, reading_in_use(),
        )).outerjoin(Post, Post.id == ImageRecord.primary_post_id)
        .where(ImageRecord.id.in_(ids))
    ).all()
    return {
        r.id: ic.trusted_language(
            r.language, r.language_confidence, cfg.translation_min_confidence,
            r.language_chars,
        ) or lc.declared_language(r.post_title)
        for r in rows
    }


def _pairs(session, artists: list[int], limit: int):
    lead = aliased(ImageRecord)
    copy = aliased(ImageRecord)
    return session.execute(
        select(
            copy.id, copy.path, copy.width, copy.height, copy.phash,
            lead.id, lead.path, lead.width, lead.height, lead.phash,
        ).select_from(ImageVariant)
        .join(copy, copy.id == ImageVariant.image_id)
        .join(lead, lead.id == ImageVariant.lead_id)
        .where(copy.artist_id.in_(artists))
        .order_by(ImageVariant.image_id)
        .limit(limit)
    ).all()


def _summary(name: str, values: list[float]) -> str:
    if not values:
        return f"{name}: no pairs"
    values = sorted(values)
    cut = statistics.quantiles(values, n=20) if len(values) > 1 else values * 19
    return (f"{name}: {len(values)} pairs · min {values[0]:.1f} · 5% {cut[0]:.1f} · "
            f"median {statistics.median(values):.1f} · 95% {cut[-1]:.1f} · max {values[-1]:.1f}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--artist", type=int, action="append", required=True,
                    help="an artist id whose copy groups to measure (repeatable)")
    ap.add_argument("--limit", type=int, default=300, help="most pairs to measure")
    args = ap.parse_args(argv)

    same: list[float] = []
    other: list[float] = []
    with sync_session_factory()() as session:
        pairs = _pairs(session, args.artist, args.limit)
        langs = _languages(session, {r[0] for r in pairs} | {r[5] for r in pairs})
        print(f"detail limit {DETAIL_MAX_TILE_DIFF}")
        print("copy\tlead\tcopy size\tlead size\tlanguages\thash bits\t"
              "fingerprint\tdetail\timport")
        for cid, cpath, cw, ch, cph, lid, lpath, lw, lh, lph in pairs:
            pa, pb = prints_path(Path(cpath or "")), prints_path(Path(lpath or ""))
            measured = detail_diff(pa.detail, pb.detail) if pa and pb else None
            fp = bool(pa and pb) and fingerprints_match(pa.fingerprint, pb.fingerprint)
            merge = same_picture(pa, pb)
            la, lb = langs.get(cid), langs.get(lid)
            kind = "?" if not (la and lb) else ("same" if la == lb else "other")
            if measured is not None and kind == "same":
                same.append(measured)
            elif measured is not None and kind == "other":
                other.append(measured)
            dist = hamming(hash_bits(cph), hash_bits(lph))
            print(f"{cid}\t{lid}\t{cw}x{ch}\t{lw}x{lh}\t{la or '?'}/{lb or '?'} ({kind})\t"
                  f"{dist if dist is not None else '?'}\t{'match' if fp else 'differs'}\t"
                  f"{'unreadable' if measured is None else f'{measured:.1f}'}\t"
                  f"{'merge' if merge else 'keep both'}")
    print()
    print(_summary("same language (should merge)", same))
    print(_summary("other language (must be kept)", other))
    return 0


if __name__ == "__main__":
    sys.exit(main())
