"""SigLIP on demand, for search by description and for finding a picture.

A typed description ("girl with a red umbrella in the rain") is turned into a
vector in the same space as every picture's SigLIP embedding, so the gallery
can rank pictures by how well they match it. A picture dropped on the gallery
to find (api/gallery.py, `/lookup`) is turned into one the same way, by the
model's image half, so the library's closest-looking pictures can be found.
Each half is loaded the first time it is asked for; the image half adds about
0.8 GB while it is loaded.

**It runs in a helper process that exits when idle.** The first description
search starts the helper (`python -m backend.app.services.ml.text_encoder`),
which loads the model's text half (about 1.4 GB at bfloat16 for SigLIP 2
so400m) and answers over a Unix socket. After `TEXT_ENCODER_IDLE_SECONDS`
(5 minutes by default) with no search it exits, and the operating system takes
back all of its memory. A model freed inside a long-lived process doesn't give
memory back that reliably: torch's libraries stay mapped and the C allocator
keeps freed pages. The web workers never import torch.

All web workers in a container share the one helper: the socket and the lock
file live in the container's temp folder, and a worker that finds no helper
starts one under the lock, so two workers searching at once still load the
model once.

The model files come from the opt-in model download (`missing_files` says what
is absent); the helper loads with `local_files_only`, so a search never reaches
the network.

A model is supported when its tokenizer is a plain `tokenizer.json`, as every
SigLIP 2 checkpoint's is. The original SigLIP's tokenizer needs the
sentencepiece package, which the image doesn't ship. The fixed-resolution
SigLIP 2 checkpoints (google/siglip2-so400m-patch16-512 among them) declare the
original SigLIP architecture in their config and only carry SigLIP 2's
tokenizer, so the architecture alone doesn't say which a model is.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import io
import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .embedder import model_source

SOCKET_PATH = Path(os.environ.get(
    "TEXT_ENCODER_SOCKET", str(Path(tempfile.gettempdir()) / "fc-text-encoder.sock"),
))
_LOCK_PATH = SOCKET_PATH.with_suffix(".lock")
IDLE_SECONDS = int(os.environ.get("TEXT_ENCODER_IDLE_SECONDS", "300"))

# SigLIP text models are trained on 64 tokens padded to full length, and SigLIP
# 2 on lower-cased text; queries are prepared the same way.
_MAX_TOKENS = 64
# How long a search waits for its answer. The first search after the helper
# starts includes loading the model from disk, which takes tens of seconds.
_ANSWER_TIMEOUT = 180
_START_TIMEOUT = 30

# The text half's class, by the `model_type` in the model's config.json.
TEXT_MODEL_CLASSES = {"siglip": "SiglipTextModel", "siglip2": "Siglip2TextModel"}
# The image half's, likewise. Its pooled output is the picture's embedding,
# the same vector the library's pictures were embedded to.
VISION_MODEL_CLASSES = {"siglip": "SiglipVisionModel", "siglip2": "Siglip2VisionModel"}
_REQUIRED_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json")
# What the image half needs beyond the shared config and weights: how a
# picture is resized and normalized before it goes in.
_IMAGE_FILES = ("preprocessor_config.json",)
_WEIGHT_FILES = ("model.safetensors", "model.safetensors.index.json")


class TextEncoderError(Exception):
    """A description search that can't be answered.

    `code` is "missing_files" (the model download is needed), "unsupported"
    (the library's model has no supported text half) or "failed"."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---- which files are present (web side, no torch) ---------------------------

def _local_file(model_name: str, filename: str) -> str | None:
    src = model_source(model_name)
    if os.path.isdir(src):
        path = Path(src) / filename
        return str(path) if path.is_file() else None
    from huggingface_hub import try_to_load_from_cache

    found = try_to_load_from_cache(src, filename)
    return found if isinstance(found, str) else None


def missing_files(model_name: str) -> list[str]:
    """The files description search needs that aren't on this server yet."""
    missing = [f for f in _REQUIRED_FILES if _local_file(model_name, f) is None]
    if not any(_local_file(model_name, f) for f in _WEIGHT_FILES):
        missing.append(_WEIGHT_FILES[0])
    return missing


def missing_image_files(model_name: str) -> list[str]:
    """The files finding a picture needs that aren't on this server yet: the
    description-search files plus the image preprocessing settings."""
    return missing_files(model_name) + [
        f for f in _IMAGE_FILES if _local_file(model_name, f) is None
    ]


def model_type(model_name: str) -> str | None:
    """The model's `model_type` from its config.json, when that is on disk."""
    path = _local_file(model_name, "config.json")
    if path is None:
        return None
    try:
        return json.loads(Path(path).read_text()).get("model_type")
    except (OSError, ValueError):
        return None


def supported(model_name: str) -> bool:
    """Whether description search works with this model: a SigLIP-family
    architecture with a plain `tokenizer.json`. Before that file is downloaded,
    a SigLIP 2 name stands in for it, so the download is offered."""
    kind = model_type(model_name)
    if kind is not None and kind not in TEXT_MODEL_CLASSES:
        return False
    if _local_file(model_name, "tokenizer.json") is not None:
        return True
    return "siglip2" in model_name.lower()


# ---- client (web side) -------------------------------------------------------

def _ask(request: dict) -> list[float]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(_ANSWER_TIMEOUT)
        sock.connect(str(SOCKET_PATH))
        sock.sendall(json.dumps(request).encode() + b"\n")
        with sock.makefile("rb") as answer:
            line = answer.readline()
    if not line:
        raise ConnectionResetError("text encoder closed the connection")
    reply = json.loads(line)
    if "error" in reply:
        raise TextEncoderError(reply.get("code", "failed"), reply["error"])
    return reply["vector"]


def _start_helper() -> None:
    """Start the helper detached from this worker, so it's reaped by the
    container's init when it exits rather than left as this worker's zombie."""
    root = Path(__file__).resolve().parents[4]
    cmd = shlex.join([sys.executable, "-m", "backend.app.services.ml.text_encoder"])
    env = {**os.environ, "PYTHONPATH": str(root)}
    subprocess.run(["sh", "-c", f"{cmd} &"], cwd=root, env=env, check=True)
    deadline = time.monotonic() + _START_TIMEOUT
    while time.monotonic() < deadline:
        if SOCKET_PATH.exists():
            with contextlib.suppress(OSError):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.connect(str(SOCKET_PATH))
                return
        time.sleep(0.2)
    raise TextEncoderError("failed", "the text encoder did not start")


def _request(request: dict) -> list[float]:
    """Ask the helper, starting it if it isn't running."""
    try:
        return _ask(request)
    except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError):
        pass  # no helper, or it exited between our connect and its answer
    with open(_LOCK_PATH, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _ask(request)  # another worker started it meanwhile
        except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError):
            with contextlib.suppress(FileNotFoundError):
                SOCKET_PATH.unlink()
            _start_helper()
    return _ask(request)


def encode_text(model_name: str, text: str) -> list[float]:
    """The unit-length text vector for `text`, starting the helper if it isn't
    running. Blocking: call it from a worker thread."""
    return _request({"model": model_name, "text": text})


def encode_image(model_name: str, data: bytes) -> list[float]:
    """The unit-length vector for the picture in `data` (the file's bytes), in
    the same space as the library's embeddings. Blocking: call it from a
    worker thread. The bytes go to the helper over its socket and are never
    written to disk."""
    return _request({"model": model_name, "image": base64.b64encode(data).decode("ascii")})


# ---- helper process (`python -m backend.app.services.ml.text_encoder`) -------

class _Model:
    """The halves of one model, each loaded when first asked for. Asking for
    another model drops both."""

    def __init__(self) -> None:
        self.name: str | None = None
        self.tokenizer = None
        self.model = None
        self.processor = None
        self.vision = None
        self.torch = None

    def _switch(self, model_name: str) -> None:
        if self.name != model_name:
            self.tokenizer = self.model = self.processor = self.vision = None
            self.name = model_name

    def _torch(self):
        if self.torch is None:
            import torch

            from .embedder import _INTRA_OP_THREADS

            torch.set_num_threads(_INTRA_OP_THREADS)
            self.torch = torch
        return self.torch

    def load(self, model_name: str) -> None:
        """Load the text half."""
        self._switch(model_name)
        if self.model is not None:
            return
        kind = model_type(model_name)
        if missing_files(model_name):
            raise TextEncoderError(
                "missing_files", f"the files for {model_name} aren't downloaded",
            )
        if kind not in TEXT_MODEL_CLASSES:
            raise TextEncoderError(
                "unsupported", f"search by description needs a SigLIP 2 model, not {model_name}",
            )
        import transformers

        torch = self._torch()
        src = model_source(model_name)
        cls = getattr(transformers, TEXT_MODEL_CLASSES[kind])
        self.tokenizer = transformers.AutoTokenizer.from_pretrained(src, local_files_only=True)
        # bfloat16 halves the memory of the 700M-parameter text half; the
        # vector is only used to rank by cosine, which the precision doesn't
        # change in any way a search can see.
        self.model = cls.from_pretrained(src, local_files_only=True, dtype=torch.bfloat16)
        self.model.eval()

    def load_vision(self, model_name: str) -> None:
        """Load the image half and its preprocessing."""
        self._switch(model_name)
        if self.vision is not None:
            return
        kind = model_type(model_name)
        if missing_image_files(model_name):
            raise TextEncoderError(
                "missing_files", f"the files for {model_name} aren't downloaded",
            )
        if kind not in VISION_MODEL_CLASSES:
            raise TextEncoderError(
                "unsupported", f"finding a picture needs a SigLIP model, not {model_name}",
            )
        import transformers

        torch = self._torch()
        src = model_source(model_name)
        cls = getattr(transformers, VISION_MODEL_CLASSES[kind])
        self.processor = transformers.AutoImageProcessor.from_pretrained(
            src, local_files_only=True,
        )
        # bfloat16 for the same reason as the text half: it only ranks.
        self.vision = cls.from_pretrained(src, local_files_only=True, dtype=torch.bfloat16)
        self.vision.eval()

    def encode(self, text: str) -> list[float]:
        inputs = self.tokenizer(
            [text.lower()], padding="max_length", max_length=_MAX_TOKENS,
            truncation=True, return_tensors="pt",
        )
        with self.torch.inference_mode():
            vec = self.model(**inputs).pooler_output[0].float()
        vec = vec / vec.norm().clamp_min(1e-12)
        return vec.tolist()

    def encode_image(self, data: bytes) -> list[float]:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            im.seek(0)  # an animation's first frame, as the library's embeddings use
            picture = im.convert("RGB")
        inputs = self.processor(images=picture, return_tensors="pt")
        inputs["pixel_values"] = inputs["pixel_values"].to(self.torch.bfloat16)
        with self.torch.inference_mode():
            vec = self.vision(**inputs).pooler_output[0].float()
        vec = vec / vec.norm().clamp_min(1e-12)
        return vec.tolist()


def _answer(conn: socket.socket, model: _Model) -> None:
    with conn, conn.makefile("rb") as reader:
        line = reader.readline()
        if not line:
            return
        try:
            req = json.loads(line)
            if "image" in req:
                model.load_vision(req["model"])
                reply = {"vector": model.encode_image(base64.b64decode(req["image"]))}
            else:
                model.load(req["model"])
                reply = {"vector": model.encode(req["text"])}
        except TextEncoderError as exc:
            reply = {"error": str(exc), "code": exc.code}
        except Exception as exc:  # noqa: BLE001 — reported to the caller, logged here
            print(f"[text-encoder] failed: {exc!r}", file=sys.stderr, flush=True)
            reply = {"error": f"the text encoder failed: {exc}", "code": "failed"}
        conn.sendall(json.dumps(reply).encode() + b"\n")


def serve(idle_seconds: int = IDLE_SECONDS) -> None:
    """Answer searches until `idle_seconds` pass with none, then exit."""
    with contextlib.suppress(FileNotFoundError):
        SOCKET_PATH.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(SOCKET_PATH))
    server.listen(16)
    server.settimeout(idle_seconds)
    model = _Model()
    print(f"[text-encoder] listening on {SOCKET_PATH}", file=sys.stderr, flush=True)
    try:
        while True:
            try:
                conn, _addr = server.accept()
            except TimeoutError:
                break
            conn.settimeout(_ANSWER_TIMEOUT)
            _answer(conn, model)
    finally:
        # Unlink before closing, so a worker that connects in between gets
        # "no such file" and starts a new helper instead of waiting on this one.
        with contextlib.suppress(FileNotFoundError):
            SOCKET_PATH.unlink()
        server.close()
    print(f"[text-encoder] idle for {idle_seconds}s, exiting", file=sys.stderr, flush=True)


if __name__ == "__main__":
    serve()
