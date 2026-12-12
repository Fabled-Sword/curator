"""Filesystem path helpers — destination derivation, hash-suffixed names."""

import re
from pathlib import Path

_MAX_EXT_LEN = 16

# A Patreon/gallery CDN URL embeds a 32-char hex (MD5) path segment that is the
# file's stable per-file identity — the same role gallery-dl's `_filehash`
# plays. It is the join key between a post body `<img src=CDN>` and the local
# copy we downloaded (extract_media dedups content vs gallery images by it), so
# this ONE extractor must be used for both capture-time persistence and
# render-time matching — they cannot be allowed to drift. Match the FIRST 32-hex
# run anywhere in the URL (path or query); real CDN URLs carry exactly one.
_FILEHASH_RE = re.compile(r"([0-9a-fA-F]{32})")


def filehash_from_url(url: str | None) -> str | None:
    """The 32-char hex (MD5) CDN identity segment of `url`, lowercased, or None
    when the URL is empty / carries no such segment."""
    if not url:
        return None
    match = _FILEHASH_RE.search(url)
    return match.group(1).lower() if match else None


def safe_ext(name: str | Path) -> str:
    """Conservatively extract a short, alphanumeric file extension.

    gallery-dl and Patreon CDN URLs produce basenames with URL-encoded
    query-string artifacts, so `Path.suffix` can return 50+ chars of base64-ish
    junk that blows bounded VARCHAR columns (e.g. PostAttachment.ext varchar(32)).
    Accept only a suffix ≤16 chars whose post-dot characters are all alphanumeric;
    otherwise return "" (no known extension). ONE
    impl for the importer and the native Patreon client.
    """
    suffix = Path(name).suffix.lower()
    if not suffix or len(suffix) > _MAX_EXT_LEN:
        return ""
    if not all(c.isalnum() for c in suffix[1:]):
        return ""
    return suffix


# A downloader's own folder, above everything it saves. gallery-dl's default
# layout is `gallery-dl/<site>/<creator>/…`.
_DOWNLOADER_FOLDERS = frozenset({"gallery-dl"})

# gallery-dl's names for the art sites it saves from, as it names their
# folders. A folder by one of these names above a creator's folder is the
# site, not an artist.
SITE_FOLDERS = frozenset({
    "artstation", "bluesky", "boosty", "coomerparty", "danbooru",
    "deviantart", "discord", "e621", "fanbox", "fantia", "furaffinity",
    "gelbooru", "gumroad", "hentaifoundry", "inkbunny", "instagram",
    "itaku", "kemonoparty", "newgrounds", "patreon", "pixiv", "reddit",
    "rule34", "sankaku", "subscribestar", "tumblr", "twitter", "weasyl",
})


def _artist_first(parts: list[str]) -> list[str]:
    """Folder names reordered so the artist's comes first: a downloader's
    folder is dropped, and a site folder above the artist's moves below it,
    where the library keeps it (`<artist>/<site>/…`). A site folder holding
    files directly names no artist, so it is dropped too."""
    if parts and parts[0].lower() in _DOWNLOADER_FOLDERS:
        parts = parts[1:]
    if parts and parts[0].lower() in SITE_FOLDERS:
        parts = [parts[1], parts[0], *parts[2:]] if len(parts) > 1 else []
    return parts


def derive_subdir(source_path: Path, import_root: Path) -> str:
    """Returns the folder source_path goes to in the library, relative to
    the library root, read from where it sits under import_root.

    The first folder is the artist's. Nested paths keep their hierarchy,
    and gallery-dl's own layout is turned artist-first.

        import_root=/import
        source_path=/import/Alice/sub/x.png                    -> "Alice/sub"
        source_path=/import/Alice/x.png                        -> "Alice"
        source_path=/import/x.png                              -> ""
        source_path=/import/gallery-dl/patreon/Alice/1/x.png   -> "Alice/patreon/1"
        source_path=/import/patreon/Alice/x.png                -> "Alice/patreon"
    """
    try:
        rel = source_path.parent.relative_to(import_root)
    except ValueError:
        return ""
    parts = _artist_first(list(rel.parts))
    return str(Path(*parts)) if parts else ""


def canonical_subdir(subdir: str, artist_slug: str | None) -> str:
    """`subdir` with its TOP-LEVEL segment replaced by the artist's slug.

        canonical_subdir("Brindle/patreon", "brindle")  -> "brindle/patreon"
        canonical_subdir("Brindle", "brindle")          -> "brindle"
        canonical_subdir("Brindle/patreon", None)     -> "Brindle/patreon"
        canonical_subdir("", "brindle")               -> ""

    `derive_subdir` mirrors the IMPORT tree's folder names verbatim, so a
    filesystem import out of `/import/Brindle/...` used to write
    `<content_root>/Brindle/...` while the download path wrote `<root>/brindle/...`
    for the very same Artist row. One artist, two directories, forever — 57
    such families had accumulated by 2026-09-21, and the database never had
    duplicate artists at all.

    The slug is the canonical name because it is the Artist row's own
    identifier: it is what `/api/artists` reports, what the ingesters already
    write, and the one spelling that cannot vary with how a folder happened to
    be capitalised on the way in.

    Two deliberate pass-throughs. NO artist resolved means there is nothing
    authoritative to canonicalise against, and an EMPTY subdir is a file
    landing at the images root — those have no artist folder to correct, and
    what becomes of them is its own decision, not a side effect
    of this helper.
    """
    if not artist_slug or not subdir:
        return subdir
    return str(Path(artist_slug, *Path(subdir).parts[1:]))


def hash_suffixed_name(stem: str, sha256_hex: str, ext: str) -> str:
    """Builds 'stem__<first10ofhash><ext>'.

    A stem that already ends with this file's own suffix keeps it as it is: a
    file named by a library (this one or an earlier one) and imported again
    gets the same name, not the suffix twice. A stem ending with a different
    file's suffix still gets this file's, since that name no longer matches
    the bytes.

    Examples:
        hash_suffixed_name("photo", "abcdef1234567890...", ".png")
            -> "photo__abcdef1234.png"
        hash_suffixed_name("photo__abcdef1234", "abcdef1234567890...", ".png")
            -> "photo__abcdef1234.png"
    """
    suffix = f"__{sha256_hex[:10]}"
    if stem.endswith(suffix):
        return f"{stem}{ext}"
    return f"{stem}{suffix}{ext}"


def derive_top_level_artist(source_path: Path, import_root: Path) -> str | None:
    """Returns the artist's folder name under import_root (see derive_subdir
    for gallery-dl's layout), or None when no folder names one. The reserved
    `collections/` folder names no artist (see collection_folder).
    """
    subdir = derive_subdir(source_path, import_root)
    if not subdir:
        return None
    top = subdir.split("/", 1)[0]
    return None if top.lower() == COLLECTIONS_DIR else top


# The import folder's reserved top folder. Each folder directly inside it is a
# collection (models.collection) of that name, and its pictures get no artist:
#   /import/collections/Memes/x.png         -> collection "Memes"
#   /import/collections/Memes/cats/y.png    -> collection "Memes" (sub-folder kept)
#   /import/collections/z.png               -> no collection, no artist
COLLECTIONS_DIR = "collections"
# Where those pictures live in the library: `_collections/<slug>/…`. The
# leading underscore keeps the library scan and clean-up from reading it as an
# artist's folder.
LIBRARY_COLLECTIONS_DIR = "_collections"


def collection_folder(source_path: Path, import_root: Path) -> tuple[str, list[str]] | None:
    """For a file under the import folder's `collections/`, the collection
    folder's name and the sub-folders below it; None for any other file.
    A file directly inside `collections/` gives ("", []): it is in that folder
    but in no collection."""
    try:
        parts = source_path.parent.relative_to(import_root).parts
    except ValueError:
        return None
    if not parts or parts[0].lower() != COLLECTIONS_DIR:
        return None
    if len(parts) == 1:
        return "", []
    return parts[1], list(parts[2:])
