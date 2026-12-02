import os
import stat

import pytest

from backend.app.services.credential_crypto import (
    CredentialCrypto,
    InvalidCredentialBlob,
)

pytestmark = pytest.mark.integration


def test_load_or_create_writes_key_with_mode_0600(tmp_path):
    key_path = tmp_path / "secrets" / "credential_key.b64"
    CredentialCrypto(key_path, create=True)
    assert key_path.exists()
    mode = stat.S_IMODE(os.stat(key_path).st_mode)
    assert mode == 0o600
    # parent dir is 0o700
    parent_mode = stat.S_IMODE(os.stat(key_path.parent).st_mode)
    assert parent_mode == 0o700


def test_load_existing_key_is_idempotent(tmp_path):
    key_path = tmp_path / "credential_key.b64"
    crypto1 = CredentialCrypto(key_path, create=True)
    contents_after_first = key_path.read_bytes()
    crypto2 = CredentialCrypto(key_path, create=True)
    contents_after_second = key_path.read_bytes()
    assert contents_after_first == contents_after_second
    # And both crypto instances decrypt each other's ciphertext
    ct = crypto1.encrypt("hello")
    assert crypto2.decrypt(ct) == "hello"


def test_encrypt_decrypt_round_trip(tmp_path):
    crypto = CredentialCrypto(tmp_path / "k", create=True)
    plaintext = "domain.com\tTRUE\t/\tTRUE\t1700000000\tname\tvalue"
    ct = crypto.encrypt(plaintext)
    assert isinstance(ct, bytes)
    assert ct != plaintext.encode()
    assert crypto.decrypt(ct) == plaintext


def test_decrypt_with_wrong_key_raises(tmp_path):
    crypto_a = CredentialCrypto(tmp_path / "a", create=True)
    crypto_b = CredentialCrypto(tmp_path / "b", create=True)
    ct = crypto_a.encrypt("secret")
    with pytest.raises(InvalidCredentialBlob):
        crypto_b.decrypt(ct)


def test_opening_without_a_key_file_raises_and_makes_none(tmp_path):
    """Only sealing makes a key. Opening with none raises, and leaves no key
    behind: a key minted here could never open what was sealed before."""
    from backend.app.services.credential_crypto import MissingCredentialKey
    path = tmp_path / "absent.b64"
    with pytest.raises(MissingCredentialKey):
        CredentialCrypto(path)
    assert not path.exists()


def test_a_missing_key_reads_as_an_unopenable_secret():
    """Callers catch InvalidCredentialBlob to ask for the secret again; a
    missing key file has to take that same path, not escape as an error."""
    from backend.app.services.credential_crypto import MissingCredentialKey
    assert issubclass(MissingCredentialKey, InvalidCredentialBlob)


def test_the_first_seal_creates_the_key_and_a_lost_key_asks_again(tmp_path, monkeypatch):
    """The backup destination's whole life with the key: no key until a secret
    is saved, the saved secret opens, and once the key file is lost (a restore
    without /config/secrets) the secret reads as unopenable, and saving it again
    makes a new key that opens it."""
    from backend.app.services import backup_destination
    path = tmp_path / "secrets" / "credential_key.b64"
    monkeypatch.setattr(backup_destination, "KEY_PATH", path)

    assert not path.exists()
    sealed = backup_destination.seal("s3cr3t-example")
    assert path.exists()
    assert backup_destination.unseal(sealed) == "s3cr3t-example"

    path.unlink()
    with pytest.raises(InvalidCredentialBlob):
        backup_destination.unseal(sealed)

    resealed = backup_destination.seal("s3cr3t-example")
    assert backup_destination.unseal(resealed) == "s3cr3t-example"


# --- the first-seal race ------------------------------------------------------


def test_every_process_sealing_at_once_ends_up_with_the_same_key(tmp_path):
    """Run 7368's smoke, and the reason the key write is a link rather than a
    write.

    Several processes can seal at once (hypercorn's workers, the Celery lanes),
    so they can reach the key's creation together. `write_bytes`
    creates the file at size zero and fills it a moment later, which gave a
    second process an `exists()` of True and a `read_bytes()` of b"":

        ValueError: Fernet key must be 32 url-safe base64-encoded bytes.

    Threads rather than processes because the failure is about the ORDER of
    two filesystem operations, which threads reproduce and which a subprocess
    fixture would make this suite pay for on every run.

    What is asserted is AGREEMENT, not merely that nobody crashed: a race that
    left each worker holding its own key would pass a "did it raise" check and
    produce a system where a credential written by one worker cannot be read
    by the next.
    """
    import threading

    path = tmp_path / "secrets" / "credential_key.b64"
    keys: list[bytes] = []
    errors: list[Exception] = []
    start = threading.Barrier(8)

    def bootstrap():
        try:
            start.wait(timeout=5)
            CredentialCrypto(path, create=True)
            keys.append(path.read_bytes())
        except Exception as exc:  # noqa: BLE001 — recorded, asserted below
            errors.append(exc)

    threads = [threading.Thread(target=bootstrap) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    assert len(keys) == 8
    assert len(set(keys)) == 1, "the workers disagree about the credential key"


def test_creating_the_key_leaves_no_temp_file_behind(tmp_path):
    """The temp file is an implementation detail of the atomic write and must
    not survive it — a stray `.credential_key.b64.<pid>.tmp` in the secrets
    directory is a copy of the key with nothing guarding it."""
    path = tmp_path / "secrets" / "credential_key.b64"
    CredentialCrypto(path, create=True)

    assert sorted(p.name for p in path.parent.iterdir()) == ["credential_key.b64"]
