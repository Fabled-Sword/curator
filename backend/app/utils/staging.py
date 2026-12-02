"""Staging files: a download or copy still being written.

A downloader writing into the import folder, and the importer and
attachment_store writing into the library, write under a staging name and
`os.replace()` it into place when the write completes. So a write killed
midway leaves a staging file, never a truncated final file. Any other file is
complete.
"""
from pathlib import Path

TEMP_STAGING_SUFFIXES = (".part", ".partial")
# megatools stages a Mega download as `.megatmp.<id>` in the target dir.
TEMP_STAGING_PREFIXES = (".megatmp.",)


def is_temp_staging_file(path: Path) -> bool:
    """True for a downloader's staging file: one that never becomes library
    content under that name, so a stale one is safe to delete."""
    return path.suffix in TEMP_STAGING_SUFFIXES or path.name.startswith(
        TEMP_STAGING_PREFIXES
    )
