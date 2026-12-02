"""Tags named in the metadata files that arrive beside a picture.

Two shapes are read:

- A post record (gallery-dl's JSON, or Curator's own downloads): its `tags`
  value, either a list of names, a dict of lists keyed by category (each name
  is then prefixed `category:`, except `general`), or one string of
  space-separated names (the booru convention).
- A Hydrus export sidecar beside the file: `x.jpg.txt` with one tag per line,
  or `x.jpg.json` holding a list of tags or an object with a `tags` list.
  Hydrus writes `namespace:tag` names (`character:alice`), kept as written.

Names are trimmed, whitespace runs collapsed, capped at MAX_SIDECAR_TAG
characters, and de-duplicated ignoring case, keeping the first spelling.
"""

import json
from pathlib import Path

from ..models.sidecar_tag import MAX_SIDECAR_TAG


def clean_tags(values) -> list[str]:
    out: dict[str, str] = {}
    for v in values:
        if not isinstance(v, str):
            continue
        name = " ".join(v.split())[:MAX_SIDECAR_TAG].strip()
        if name and name.lower() not in out:
            out[name.lower()] = name
    return list(out.values())


def post_tags(record: dict | None) -> list[str]:
    """The tags a post record names; [] when it names none."""
    if not isinstance(record, dict):
        return []
    raw = record.get("tags")
    if isinstance(raw, str):
        return clean_tags(raw.split())
    if isinstance(raw, list):
        return clean_tags(raw)
    if isinstance(raw, dict):
        names = []
        for category, values in raw.items():
            if not isinstance(values, list):
                continue
            prefix = "" if category == "general" else f"{category}:"
            names.extend(f"{prefix}{v}" for v in values if isinstance(v, str))
        return clean_tags(names)
    return []


# What a `namespace:` prefix says a tag is. Hydrus writes `character:`,
# `series:`, `person:`; a booru post record's category dict gives
# `character:`, `copyright:`. None means the tag names something Curator
# keeps elsewhere (the artist) or nothing worth a tag (a page number, a
# rating), so it is never suggested. A prefix not listed here is part of the
# name (`re:zero`), and the tag has no stated kind.
NAMESPACE_KINDS: dict[str, str | None] = {
    "character": "character",
    "person": "character",
    "series": "fandom",
    "copyright": "fandom",
    "fandom": "fandom",
    "general": "general",
    "creator": None,
    "artist": None,
    "studio": None,
    "title": None,
    "page": None,
    "chapter": None,
    "volume": None,
    "meta": None,
    "rating": None,
    "filename": None,
    "source": None,
    "url": None,
    "system": None,
}


def split_namespace(raw: str) -> tuple[str | None, str] | None:
    """(kind, name) for one sidecar tag: kind from its namespace prefix, or
    None when it has none; underscores read as spaces (`blue_sky`). None when
    the tag is never suggested (a skipped namespace, or no name left)."""
    kind = None
    name = raw
    if ":" in raw:
        prefix, rest = raw.split(":", 1)
        if prefix.strip().lower() in NAMESPACE_KINDS:
            kind = NAMESPACE_KINDS[prefix.strip().lower()]
            if kind is None:
                return None
            name = rest
    name = " ".join(name.replace("_", " ").split())
    if not name:
        return None
    return kind, name


def hydrus_txt(media: Path) -> Path:
    return Path(str(media) + ".txt")


def is_hydrus_txt(path: Path) -> bool:
    """A `.txt` file named after the file beside it (`x.jpg.txt` next to
    `x.jpg`) is a Hydrus tag sidecar, not content. Any other `.txt` (a post's
    readme) is."""
    if path.suffix.lower() != ".txt":
        return False
    media = path.with_suffix("")
    return media.suffix != "" and media.is_file()


def is_hydrus_json(data) -> bool:
    """Whether parsed sidecar JSON was written by Hydrus rather than being a
    post record. Hydrus writes a bare list, or an object holding a `tags`
    list; a post record (gallery-dl, Curator) always names its `category`
    (the platform)."""
    if isinstance(data, list):
        return True
    return (
        isinstance(data, dict) and "category" not in data
        and isinstance(data.get("tags"), list)
    )


def _hydrus_json(data) -> list[str] | None:
    """Tags from a Hydrus JSON sidecar, or None when the JSON is a post record."""
    if not is_hydrus_json(data):
        return None
    return clean_tags(data if isinstance(data, list) else data["tags"])


def hydrus_tags(media: Path) -> list[str] | None:
    """The tags a Hydrus sidecar beside `media` names, or None when there is
    no Hydrus sidecar (so the picture's stored Hydrus tags are left alone).
    An empty list means the sidecar exists and names no tags."""
    txt = hydrus_txt(media)
    if txt.is_file():
        try:
            return clean_tags(txt.read_text("utf-8", errors="replace").splitlines())
        except OSError:
            return None
    js = Path(str(media) + ".json")
    if js.is_file():
        try:
            return _hydrus_json(json.loads(js.read_text("utf-8")))
        except (OSError, ValueError):
            return None
    return None
