"""Where Curator's files live inside the container.

Two mounts:

- `/media` is the content folder, shareable with a downloader. It holds
  `content/` (the library) and `import/` (where new files arrive). A hard link only works inside one mount, so the library and the
  import folder sit under the same one and an import costs no extra space.
- `/config` holds Curator's own working files, which no other tool needs:
  thumbnails, database backups, the credential key, quarantined files and ML
  model weights.
"""

from pathlib import Path

MEDIA_ROOT = Path("/media")
CONTENT_ROOT = MEDIA_ROOT / "content"

CONFIG_ROOT = Path("/config")
THUMBS_DIR = CONFIG_ROOT / "thumbs"
BACKUPS_DIR = CONFIG_ROOT / "backups"
SECRETS_DIR = CONFIG_ROOT / "secrets"
QUARANTINE_DIR = CONFIG_ROOT / "quarantine"
# Blurred copies of series pages a reader hasn't been given yet
# (services/locked_preview.py). Not served as a folder.
LOCKED_DIR = CONFIG_ROOT / "locked"

CREDENTIAL_KEY_PATH = SECRETS_DIR / "credential_key.b64"

# The URL prefixes the web app serves these from.
CONTENT_URL = "/content"
THUMBS_URL = "/thumbs"
