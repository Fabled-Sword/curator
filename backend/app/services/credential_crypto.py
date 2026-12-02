"""Fernet-based encryption for the secrets Curator stores: today, the
off-site backup destination's secret key (services/backup_destination).

The key is a single 32-byte value (urlsafe-base64-encoded; what
Fernet.generate_key produces) stored at /config/secrets/credential_key.b64
(mode 0600, parent dir 0700).

It is made the first time a secret is sealed (`create=True`), never when one
is read. Reading with no key file raises `MissingCredentialKey`, which is an
`InvalidCredentialBlob`: to every caller a missing key looks exactly like a
wrong one, and both end the same way, with the person entering the secret
again. That is also the restore case, where the database came back but the
secrets folder did not: the stored secret can't be opened, the screen says so,
and saving it again makes a new key.

Back up /config/secrets/ alongside the library: losing the key file makes
the stored secrets undecryptable (recovery = enter them again).
"""

import logging
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)


class InvalidCredentialBlob(Exception):
    """Raised when a sealed secret can't be opened (wrong key, tampered blob,
    or no key at all)."""


class MissingCredentialKey(InvalidCredentialBlob):
    """There is no key file to open a sealed secret with. A kind of
    InvalidCredentialBlob, so callers that already say "enter the secret
    again" for a wrong key say it for a missing one too."""


class CredentialCrypto:
    """Fernet encrypt/decrypt with an on-disk key file.

    With `create=True` (sealing) a missing key file is made; without it
    (opening) a missing key file raises MissingCredentialKey. Production
    sites: `locations.CREDENTIAL_KEY_PATH`.
    """

    def __init__(self, key_path: Path, *, create: bool = False):
        self._key_path = Path(key_path)
        self._fernet = Fernet(self._load_or_create_key(create))

    def _load_or_create_key(self, create: bool) -> bytes:
        if self._key_path.exists():
            return self._key_path.read_bytes()
        if not create:
            raise MissingCredentialKey(f"no credential key at {self._key_path}")
        log.info("creating the credential key at %s", self._key_path)
        parent = self._key_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        os.chmod(parent, 0o700)

        # Written to a temp file and LINKED into place, not written directly.
        #
        # Several processes can seal at once (hypercorn's web workers, the
        # Celery lanes), so two of them can reach this together. A plain
        # `write_bytes` creates the file at size zero and fills it a moment
        # later, which gives a second process an `exists()` of True and a
        # `read_bytes()` of b"" — and the app dies with
        #
        #     ValueError: Fernet key must be 32 url-safe base64-encoded bytes.
        #
        # Seen on run 7368's smoke, and it is a race rather than a certainty:
        # the same image had booted cleanly on the three runs before it. A
        # first boot that fails one time in five is worse than one that fails
        # every time, because it looks like the deployment rather than the code.
        #
        # `os.link` is the atomic part: it either creates the name or raises
        # FileExistsError, and it cannot expose a half-written file. NOT
        # `os.replace`, which would succeed — so two processes that both
        # generated a key would each think they had won, and the loser's key
        # would overwrite the one the winner had already handed to Fernet.
        # `mkstemp`, not a pid-derived name. The first cut spelled the temp
        # file `.credential_key.b64.<pid>.tmp`, which assumes one bootstrap per
        # process — and the test that exercises this with eight THREADS shares
        # one pid, so all eight raced the same filename and six died with
        # FileNotFoundError when another had already unlinked it. The
        # assumption held for hypercorn's workers and would have held in
        # production; it was still an assumption the code did not need to make.
        key = Fernet.generate_key()
        fd, tmp_name = tempfile.mkstemp(
            dir=parent, prefix=f".{self._key_path.name}.", suffix=".tmp",
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
            os.chmod(tmp, 0o600)
            try:
                os.link(tmp, self._key_path)
            except FileExistsError:
                # Another process created it between our `exists()` check and
                # here. Theirs is as good as ours, and using it is what keeps
                # every worker on ONE key.
                log.info(
                    "another process created %s first; using that key",
                    self._key_path,
                )
        finally:
            tmp.unlink(missing_ok=True)
        # Read back rather than returning `key`: on the losing branch the file
        # holds somebody else's, and returning ours would leave this worker
        # encrypting with a key no other worker can read.
        return self._key_path.read_bytes()

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._fernet.decrypt(ciphertext).decode("utf-8")
        except InvalidToken as exc:
            raise InvalidCredentialBlob(
                "credential blob is corrupt or encrypted with a different key"
            ) from exc
