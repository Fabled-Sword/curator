"""sha-addressed store for preserved non-art post files.

Arbitrary binaries — never opened or validated as images. Parallels the
thumbnail store layout (<library>/attachments/<sha[:3]>/<sha><ext>).
"""

from pathlib import Path

from ..utils.place import Placement, place_file


class AttachmentStore:
    def __init__(self, content_root: Path):
        self.root = Path(content_root) / "attachments"

    def store(self, src: Path, sha256: str) -> tuple[str, Placement | None]:
        """Place src in the sha-addressed store, by hard link when it can;
        idempotent on sha. Returns the stored absolute path and how it was
        placed, or None for the placement when the store already held it."""
        ext = Path(src).suffix.lower()
        dest = self.root / sha256[:3] / f"{sha256}{ext}"
        if dest.exists():
            return str(dest), None
        return str(dest), place_file(Path(src), dest)
