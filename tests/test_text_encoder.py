"""The text encoder helper (services/ml/text_encoder.py): it answers over its
socket, for a description or a picture, passes a refusal back with its
reason, exits after its idle time and takes its socket with it, and says which
model files are missing. The model is replaced with a stand-in, so torch isn't
needed."""
import base64
import json
import threading
import time

import pytest

from backend.app.services.ml import text_encoder


class _FakeModel:
    loads = []

    def load(self, model_name):
        if model_name == "absent/model":
            raise text_encoder.TextEncoderError("missing_files", "not downloaded")
        _FakeModel.loads.append(model_name)

    def encode(self, text):
        return [float(len(text)), 0.0]

    def load_vision(self, model_name):
        _FakeModel.loads.append(f"{model_name}:vision")

    def encode_image(self, data):
        return [float(len(data)), 1.0]


def _text(model, text):
    return {"model": model, "text": text}


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """A helper serving on a temp socket in a thread, idle-timeout 1 s."""
    monkeypatch.setattr(text_encoder, "SOCKET_PATH", tmp_path / "enc.sock")
    monkeypatch.setattr(text_encoder, "_Model", _FakeModel)
    _FakeModel.loads = []
    thread = threading.Thread(target=text_encoder.serve, kwargs={"idle_seconds": 1})
    thread.start()
    deadline = time.monotonic() + 5
    while not text_encoder.SOCKET_PATH.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    yield thread
    thread.join(timeout=5)


def test_the_helper_answers_with_the_vector(helper):
    assert text_encoder._ask(_text("some/model", "a cat")) == [5.0, 0.0]
    assert text_encoder._ask(_text("some/model", "dog")) == [3.0, 0.0]
    assert _FakeModel.loads == ["some/model", "some/model"]


def test_the_helper_embeds_a_picture_with_the_image_half(helper):
    picture = base64.b64encode(b"four").decode()
    assert text_encoder._ask({"model": "some/model", "image": picture}) == [4.0, 1.0]
    assert _FakeModel.loads == ["some/model:vision"]


def test_a_refusal_comes_back_with_its_reason(helper):
    with pytest.raises(text_encoder.TextEncoderError) as err:
        text_encoder._ask(_text("absent/model", "a cat"))
    assert err.value.code == "missing_files"


def test_the_helper_exits_when_idle_and_removes_its_socket(helper):
    text_encoder._ask(_text("some/model", "a cat"))
    helper.join(timeout=5)
    assert not helper.is_alive()
    assert not text_encoder.SOCKET_PATH.exists()
    # A search after that finds no helper, which is what makes a worker start one.
    with pytest.raises(FileNotFoundError):
        text_encoder._ask(_text("some/model", "a cat"))


def _model_dir(tmp_path, monkeypatch, files, model_type="siglip2"):
    for name in files:
        body = json.dumps({"model_type": model_type}) if name == "config.json" else "x"
        (tmp_path / name).write_text(body)
    monkeypatch.setattr(text_encoder, "model_source", lambda name: str(tmp_path))


def test_missing_files_lists_what_search_still_needs(tmp_path, monkeypatch):
    _model_dir(tmp_path, monkeypatch, ["config.json", "model.safetensors"])
    assert text_encoder.missing_files("m") == ["tokenizer.json", "tokenizer_config.json"]


def test_missing_files_is_empty_when_everything_is_there(tmp_path, monkeypatch):
    _model_dir(tmp_path, monkeypatch, [
        "config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors",
    ])
    assert text_encoder.missing_files("m") == []


def test_finding_a_picture_also_needs_the_image_preprocessing(tmp_path, monkeypatch):
    _model_dir(tmp_path, monkeypatch, [
        "config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors",
    ])
    assert text_encoder.missing_image_files("m") == ["preprocessor_config.json"]
    (tmp_path / "preprocessor_config.json").write_text("{}")
    assert text_encoder.missing_image_files("m") == []


def test_weights_split_into_shards_count_as_present(tmp_path, monkeypatch):
    _model_dir(tmp_path, monkeypatch, [
        "config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json",
    ])
    assert text_encoder.missing_files("m") == []


def test_the_original_siglip_is_not_supported(tmp_path, monkeypatch):
    # Its tokenizer is a sentencepiece model, with no tokenizer.json.
    _model_dir(tmp_path, monkeypatch, ["config.json", "spiece.model"], model_type="siglip")
    assert text_encoder.supported("google/siglip-so400m-patch14-384") is False


def test_a_siglip2_checkpoint_declaring_the_siglip_architecture_is_supported(tmp_path, monkeypatch):
    # google/siglip2-so400m-patch16-512's config says model_type "siglip"; its
    # tokenizer.json is what makes it searchable.
    _model_dir(tmp_path, monkeypatch, ["config.json", "tokenizer.json"], model_type="siglip")
    assert text_encoder.supported("google/siglip2-so400m-patch16-512") is True


def test_a_non_siglip_model_is_not_supported(tmp_path, monkeypatch):
    _model_dir(tmp_path, monkeypatch, ["config.json", "tokenizer.json"], model_type="clip")
    assert text_encoder.supported("openai/clip-vit-large-patch14") is False


def test_a_model_not_downloaded_yet_is_judged_by_its_name(tmp_path, monkeypatch):
    monkeypatch.setattr(text_encoder, "model_source", lambda name: str(tmp_path))
    assert text_encoder.supported("google/siglip2-so400m-patch16-512") is True
    assert text_encoder.supported("google/siglip-so400m-patch14-384") is False
