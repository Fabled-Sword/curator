"""Put a file into the library: a hard link when it can, a copy when it can't.

A hard link gives the library a second name for the bytes already on disk, so
an import from a folder another tool keeps (a downloader's hand-off folder, a
Hydrus export) costs no extra space and leaves that folder exactly as it was.
The kernel refuses a link between two filesystems, and between two bind
mounts even of one filesystem, so every refusal falls back to an atomic copy.

Both paths write under a temporary name and rename into place, so a reader
never sees a half-written file and an existing destination is replaced in one
step.

Nothing may edit a linked library file in place: the bytes are shared with the
source name, so an in-place write would change the other tool's file too.
Curator only ever writes new files and renames them over old ones.
"""

import os
import secrets
import shutil
from pathlib import Path
from typing import Literal

Placement = Literal["linked", "copied"]


def place_file(source: Path, dest: Path) -> Placement:
    """Give `source`'s bytes the name `dest`, by hard link or by copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".{dest.name}.{secrets.token_hex(4)}.partial")
    try:
        os.link(source, temp)
        placed: Placement = "linked"
    except OSError:
        shutil.copy2(source, temp)
        placed = "copied"
    try:
        temp.replace(dest)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return placed


def can_link(source_dir: Path, dest_dir: Path) -> bool | None:
    """Whether a file in `source_dir` can be hard-linked into `dest_dir`.

    Tried for real, on the first file found under `source_dir`, because two
    bind mounts of one filesystem report the same device and still refuse the
    link. Writes and removes one name in `dest_dir`; `source_dir` is only read.
    None when `source_dir` holds no file to try it on."""
    try:
        sample = next(
            (p for p in source_dir.rglob("*")
             if p.is_file() and not p.is_symlink() and not p.name.startswith(".")),
            None,
        )
    except OSError:
        return None
    if sample is None:
        return None
    probe = dest_dir / f".linkcheck.{secrets.token_hex(4)}"
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        os.link(sample, probe)
    except OSError:
        return False
    probe.unlink(missing_ok=True)
    return True
