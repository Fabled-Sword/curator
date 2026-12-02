"""Build the demo library for Fabled Curator's README screenshots from
public-domain art.

    python make_demo_library.py OUT

Downloads the works listed in WORKS from the Art Institute of Chicago's open
access collection and writes them as an import folder,
`OUT/import/<artist>/website/<post>/NN_<title>.jpg`, each with a
gallery-dl-style sidecar (`<file>.jpg.json`) carrying the post's id, title,
text, date and the work's page on artic.edu. It also writes `OUT/tags.json`,
which maps each picture's sha256 to the tags `seed_demo.py` puts on it, and
`OUT/CREDITS.md`, one line per work.

Every work is one the museum marks public domain and releases under CC0; the
script checks that flag for each one and stops if any is missing. A "post"
here is a group of works from one series (a set of prints, a run of
paintings of one subject), so the gallery has multi-page posts to stack. The
dates on the posts are invented; the dates in the post text are the works'.

Each picture is re-saved as a JPEG without metadata, so the files carry no
EXIF. The museum serves its images through IIIF at 843 pixels wide, the size
it caches and asks API users to prefer, and the script waits a second between
requests.

Needs Pillow and the internet. The Curator image has Pillow:

    docker run --rm -v "$PWD:/work" -w /work --entrypoint python \\
        <curator image> tools/demo-library/make_demo_library.py demo
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

SEED = 20261202
API = "https://api.artic.edu/api/v1/artworks"
IIIF = "https://www.artic.edu/iiif/2/{image_id}/full/843,/0/default.jpg"
USER_AGENT = "fabled-curator-demo-library (README screenshots)"

# (artist, tags on all their work, [(post title, extra tags, [artwork ids])]).
# The ids are the museum's: https://www.artic.edu/artworks/<id>.
WORKS = [
    ("Katsushika Hokusai", ["ukiyo-e", "woodblock print", "landscape", "mount fuji"], [
        ("Thirty-six Views of Mount Fuji: the mountain itself", ["mountains"],
         [87005, 87008]),
        ("Under the Wave off Kanagawa", ["waves", "sea"], [24645]),
        ("Thirty-six Views of Mount Fuji: on the Tōkaidō", ["road", "travellers"],
         [86996, 24756, 24732]),
        ("Thirty-six Views of Mount Fuji: rivers and bridges", ["river", "bridge"],
         [24746, 24790, 10914]),
        ("Snowy Morning from Koishikawa", ["snow"], [13265]),
        ("Thirty-six Views of Mount Fuji: Kai Province", ["mountains"],
         [18969, 24786, 24794]),
        ("Enoshima Island in Sagami Province", ["sea"], [24739]),
        ("Tatekawa River Lumberyard at Honjo", ["river"], [36674]),
    ]),
    ("Utagawa Hiroshige", ["ukiyo-e", "woodblock print", "edo", "cityscape"], [
        ("One Hundred Famous Views of Edo: spring", ["spring", "blossom"],
         [26577, 13171, 34277]),
        ("One Hundred Famous Views of Edo: summer", ["summer"],
         [34100, 64447, 26522]),
        ("One Hundred Famous Views of Edo: autumn", ["autumn"],
         [13192, 34172, 34274]),
        ("One Hundred Famous Views of Edo: winter", ["winter", "snow"],
         [26601, 13183, 34096]),
        ("Clear Weather After Snow at Nihon Bridge", ["snow", "bridge"], [13199]),
        ("Night View of Matsuchi Hill and the San'ya Canal", ["night"], [33999]),
    ]),
    ("Claude Monet", ["impressionism", "oil painting"], [
        ("Stacks of Wheat", ["landscape", "series"],
         [64818, 14624, 81545, 16560, 100191]),
        ("London: Parliament and the bridges", ["river", "bridge", "fog"],
         [16584, 16544, 103139, 20701]),
        ("Étretat", ["sea", "cliffs", "boats"], [20535, 59927, 81540]),
        ("Water Lilies", ["water lilies", "garden"], [16568]),
        ("Water Lily Pond", ["water lilies", "garden"], [87088]),
        ("Cliff Walk at Pourville", ["sea", "cliffs"], [14620]),
        ("Poppy Field (Giverny)", ["flowers", "landscape"], [4783]),
    ]),
    ("Winslow Homer", ["watercolor", "american"], [
        ("Prout's Neck", ["sea", "waves"], [16815, 16818, 16821]),
        ("The Adirondacks", ["woods", "lake"], [16772, 16782, 16797, 16785]),
        ("Tynemouth", ["sea", "coast"], [16840, 16837]),
        ("The Herring Net", ["sea", "boats"], [25865]),
        ("Fishing off Scarborough", ["sea", "boats"], [16788]),
        ("The Water Fan", ["sea", "boats"], [38666]),
    ]),
    ("Mary Cassatt", ["impressionism", "portrait"], [
        ("Color prints, 1890–91: the day", ["color print", "interior"],
         [13534, 13508, 13512, 13537]),
        ("Color prints, 1890–91: mother and child", ["color print", "mother and child"],
         [13520, 13531, 13527, 13524]),
        ("The Child's Bath", ["mother and child"], [111442]),
        ("On a Balcony", ["pastel"], [26650]),
        ("Sleepy Nicolle", ["pastel", "child"], [28826]),
        ("Susan in a Straw Bonnet", ["oil painting"], [68384]),
    ]),
]


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "AIC-User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    time.sleep(1)
    return data


def describe(ids: list[int]) -> dict[int, dict]:
    """The museum's record for each work: title, artist, date and image id.
    Stops unless every work is there, marked public domain, with an image."""
    fields = "id,title,artist_title,date_display,image_id,is_public_domain"
    found: dict[int, dict] = {}
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        query = urllib.parse.urlencode({
            "ids": ",".join(map(str, chunk)), "fields": fields, "limit": len(chunk)})
        for rec in json.loads(fetch(f"{API}?{query}"))["data"]:
            found[rec["id"]] = rec
    for i in ids:
        rec = found.get(i)
        if rec is None or not rec["is_public_domain"] or not rec["image_id"]:
            raise SystemExit(f"artwork {i} is missing, not public domain, or has no image")
    return found


def clean_jpeg(data: bytes) -> bytes:
    """The picture re-saved as a plain JPEG: no EXIF, no comments."""
    with Image.open(io.BytesIO(data)) as im:
        out = io.BytesIO()
        im.convert("RGB").save(out, format="JPEG", quality=90, optimize=True)
    return out.getvalue()


def slug(text: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def main(out: Path) -> None:
    rng = random.Random(SEED)
    root = out / "import"
    ids = [i for _a, _t, posts in WORKS for _p, _x, works in posts for i in works]
    records = describe(ids)
    tags: dict[str, list[str]] = {}
    credits: list[str] = []
    post_id = 4_100_000
    start = datetime(2026, 9, 1, 17, 0)
    for artist, artist_tags, posts in WORKS:
        for title, extra_tags, works in posts:
            post_id += rng.randint(7, 90)
            when = start + timedelta(days=rng.randint(0, 85), minutes=rng.randint(0, 600))
            folder = root / artist / "website" / f"{when:%Y-%m-%d}_{post_id}_{slug(title)}"
            folder.mkdir(parents=True, exist_ok=True)
            lines = []
            for n, work_id in enumerate(works, 1):
                rec = records[work_id]
                path = folder / f"{n:02d}_{slug(rec['title'])[:60]}.jpg"
                path.write_bytes(clean_jpeg(fetch(IIIF.format(image_id=rec["image_id"]))))
                tags[hashlib.sha256(path.read_bytes()).hexdigest()] = artist_tags + extra_tags
                lines.append(f"<li>{rec['title']}, {rec['date_display']}</li>")
                credits.append(
                    f"- {rec['artist_title']}, *{rec['title']}*, {rec['date_display']}. "
                    f"https://www.artic.edu/artworks/{work_id}")
            content = (
                f"<p>{len(works)} work{'s' if len(works) > 1 else ''} by {artist}:</p>"
                f"<ul>{''.join(lines)}</ul>"
                "<p>Art Institute of Chicago, public domain (CC0).</p>"
            )
            for n, path in enumerate(sorted(folder.glob("*.jpg")), 1):
                sidecar = {
                    "category": "website",
                    "id": str(post_id),
                    "title": title,
                    "content": content,
                    "date": f"{when:%Y-%m-%d %H:%M:%S}",
                    "post_url": f"https://www.artic.edu/artworks/{works[0]}",
                    "page_count": len(works),
                    "num": n,
                }
                Path(str(path) + ".json").write_text(json.dumps(sidecar, indent=2))
            print(f"  {artist}: {title} ({len(works)})")
    (out / "tags.json").write_text(json.dumps(tags, indent=2, sort_keys=True))
    (out / "CREDITS.md").write_text(
        "Works from the Art Institute of Chicago, public domain (CC0):\n\n"
        + "\n".join(credits) + "\n")
    print(f"wrote {len(tags)} pictures under {root}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))
