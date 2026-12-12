from pathlib import Path

from backend.app.utils.paths import (
    canonical_subdir,
    collection_folder,
    derive_subdir,
    derive_top_level_artist,
    filehash_from_url,
    hash_suffixed_name,
)

IMPORT = Path("/import")


def test_filehash_from_url_extracts_lowercased_md5():
    url = "https://c10.patreonusercontent.com/4/patreon-media/p/post/1/AbC123DeF456789012345678901234EF/1/img.png?token=x"
    assert filehash_from_url(url) == "abc123def456789012345678901234ef"


def test_filehash_from_url_none_and_no_hash():
    assert filehash_from_url(None) is None
    assert filehash_from_url("") is None
    assert filehash_from_url("https://example.test/a.png") is None


def test_filehash_from_url_query_unescaping_irrelevant():
    # The hash sits in the path before the query, so entity-escaped ampersands
    # in the query never affect the match (render-time matches escaped srcs).
    base = "https://cdn.test/p/0123456789abcdef0123456789ABCDEF/x.jpg"
    assert filehash_from_url(base + "?a=1&amp;b=2") == "0123456789abcdef0123456789abcdef"


def test_derive_subdir_nested():
    assert derive_subdir(Path("/import/Alice/sub/x.png"), IMPORT) == "Alice/sub"


def test_derive_subdir_one_level():
    assert derive_subdir(Path("/import/Alice/x.png"), IMPORT) == "Alice"


def test_derive_subdir_root():
    assert derive_subdir(Path("/import/x.png"), IMPORT) == ""


def test_derive_subdir_outside_root():
    assert derive_subdir(Path("/elsewhere/x.png"), IMPORT) == ""


def test_hash_suffixed_name():
    h = "abcdef1234567890" + "0" * 48
    assert hash_suffixed_name("photo", h, ".png") == "photo__abcdef1234.png"


def test_a_file_already_named_for_its_bytes_is_not_suffixed_twice():
    h = "abcdef1234567890" + "0" * 48
    assert hash_suffixed_name("photo__abcdef1234", h, ".png") == "photo__abcdef1234.png"


def test_a_name_from_other_bytes_still_gets_this_files_suffix():
    h = "abcdef1234567890" + "0" * 48
    assert (hash_suffixed_name("photo__0123456789", h, ".png")
            == "photo__0123456789__abcdef1234.png")


def test_derive_top_level_artist_present():
    assert derive_top_level_artist(Path("/import/Alice/x.png"), IMPORT) == "Alice"


def test_derive_top_level_artist_nested():
    assert derive_top_level_artist(Path("/import/Alice/sub/x.png"), IMPORT) == "Alice"


def test_derive_top_level_artist_root():
    assert derive_top_level_artist(Path("/import/x.png"), IMPORT) is None


# --- gallery-dl's own layout: gallery-dl/<site>/<creator>/… -----------------


def test_gallery_dl_layout_files_under_the_creator_not_the_site():
    path = Path("/import/gallery-dl/patreon/Alice Art/123_Title/01_x.png")

    assert derive_top_level_artist(path, IMPORT) == "Alice Art"
    assert derive_subdir(path, IMPORT) == "Alice Art/patreon/123_Title"


def test_a_site_folder_at_the_top_moves_below_the_artist():
    path = Path("/import/subscribestar/bob/x.jpg")

    assert derive_top_level_artist(path, IMPORT) == "bob"
    assert derive_subdir(path, IMPORT) == "bob/subscribestar"


def test_a_site_folder_holding_files_directly_names_no_artist():
    """The sidecar's artist is used instead; the site is never an artist."""
    path = Path("/import/gallery-dl/subscribestar/x.jpg")

    assert derive_top_level_artist(path, IMPORT) is None
    assert derive_subdir(path, IMPORT) == ""


def test_a_site_folder_below_the_artist_stays_where_it_is():
    """The library's own layout, `<artist>/<site>/…`, reads unchanged."""
    path = Path("/import/alice/patreon/2024-01-01_1_Post/x.png")

    assert derive_top_level_artist(path, IMPORT) == "alice"
    assert derive_subdir(path, IMPORT) == "alice/patreon/2024-01-01_1_Post"


# --- canonical_subdir --------------------------------------


def test_canonical_subdir_replaces_the_top_segment():
    assert canonical_subdir("Brindle/patreon", "brindle") == "brindle/patreon"
    assert canonical_subdir("Brindle", "brindle") == "brindle"


def test_canonical_subdir_keeps_everything_below_the_artist():
    """Only the artist segment is authoritative — post folders below it are
    the downloader's business and must survive untouched."""
    assert canonical_subdir(
        "Long Meadow/patreon/2026-01-02_123_A Post", "long-meadow"
    ) == "long-meadow/patreon/2026-01-02_123_A Post"


def test_canonical_subdir_passes_through_without_an_artist():
    """No resolved artist means nothing authoritative to canonicalise against,
    so the import folder's own name stands."""
    assert canonical_subdir("Brindle/patreon", None) == "Brindle/patreon"
    assert canonical_subdir("Brindle", "") == "Brindle"


def test_canonical_subdir_leaves_the_content_root_alone():
    """An empty subdir is a file landing at the root — there is no artist
    folder to correct, and those stay where they are."""
    assert canonical_subdir("", "brindle") == ""
    assert canonical_subdir("", None) == ""


def test_canonical_subdir_is_idempotent():
    once = canonical_subdir("Brindle/patreon", "brindle")
    assert canonical_subdir(once, "brindle") == once


def test_the_collections_folder_names_a_collection_and_no_artist():
    memes = IMPORT / "collections" / "Memes" / "cats" / "x.png"
    assert collection_folder(memes, IMPORT) == ("Memes", ["cats"])
    assert derive_top_level_artist(memes, IMPORT) is None
    loose = IMPORT / "Collections" / "y.png"
    assert collection_folder(loose, IMPORT) == ("", [])
    assert derive_top_level_artist(loose, IMPORT) is None
    assert collection_folder(IMPORT / "Alice" / "collections" / "z.png", IMPORT) is None
    assert derive_top_level_artist(IMPORT / "Alice" / "z.png", IMPORT) == "Alice"
