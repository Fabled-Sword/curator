"""download_models tests. No network in CI; we test the 'already present →
skip' short-circuit by faking the expected files, and which fetch main() picks
for a model name.
"""

from unittest.mock import patch

from backend.app.scripts import download_models as dm


def test_ensure_siglip_skips_when_present(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "MODEL_ROOT", tmp_path)
    sig = tmp_path / "siglip"
    sig.mkdir(parents=True)
    (sig / "config.json").write_text("{}")
    (sig / "model.safetensors").write_bytes(b"x")
    with patch.object(dm, "_snapshot") as snap:
        dm.ensure_siglip()
        snap.assert_not_called()


def test_ensure_siglip_downloads_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "MODEL_ROOT", tmp_path)
    with patch.object(dm, "_snapshot") as snap:
        dm.ensure_siglip()
        snap.assert_called_once()


def test_main_fetches_siglip(monkeypatch):
    calls = []
    monkeypatch.setattr(dm, "ensure_siglip", lambda: calls.append("siglip"))
    assert dm.main() == 0
    assert calls == ["siglip"]


def test_main_fetches_a_named_model_into_the_cache(monkeypatch):
    """The SigLIP 2 default is loaded by name, from the Hugging Face cache, so
    that is where it has to land; MODEL_ROOT/siglip is only read for the
    original SigLIP."""
    calls = []
    monkeypatch.setattr(dm, "ensure_siglip", lambda: calls.append("siglip"))
    monkeypatch.setattr(dm, "ensure_cached", lambda name: calls.append(name))
    assert dm.main("google/siglip2-so400m-patch16-512") == 0
    assert calls == ["google/siglip2-so400m-patch16-512"]


def test_main_keeps_the_original_siglip_in_its_own_folder(monkeypatch):
    calls = []
    monkeypatch.setattr(dm, "ensure_siglip", lambda: calls.append("siglip"))
    monkeypatch.setattr(dm, "ensure_cached", lambda name: calls.append(name))
    assert dm.main(dm.SIGLIP_REPO) == 0
    assert calls == ["siglip"]


def test_ensure_cached_downloads_into_the_cache_not_a_folder():
    with patch.object(dm, "_snapshot") as snap:
        dm.ensure_cached("google/siglip2-so400m-patch16-512")
    snap.assert_called_once_with("google/siglip2-so400m-patch16-512", None, None)
