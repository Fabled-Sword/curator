"""Fetch the embedding model the CPU embed lane will load. Idempotent — only
missing files are fetched. The ensure_models task runs it when the operator
enables the ML lane, for the model ml_settings names.

Two places, matching where `Embedder` looks:
  - the original SigLIP (patch14-384) lives in MODEL_ROOT/siglip, which the
    embedder reads for that name;
  - any other model (the SigLIP 2 default among them) goes into the Hugging
    Face cache under HF_HOME, which is on the same volume and is what
    `from_pretrained` reads for a model name.
"""

import os
import sys
from pathlib import Path

MODEL_ROOT = Path(os.environ.get("ML_MODEL_DIR", "/config/models"))
SIGLIP_REPO = os.environ.get(
    "SIGLIP_HF_REPO", "google/siglip-so400m-patch14-384"
)


def _snapshot(repo_id: str, dest: Path | None, allow_patterns: list[str] | None) -> None:
    from huggingface_hub import snapshot_download

    if dest is None:
        snapshot_download(repo_id=repo_id, allow_patterns=allow_patterns)
        return
    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=repo_id,
        local_dir=str(dest),
        allow_patterns=allow_patterns,
    )


def ensure_siglip() -> None:
    dest = MODEL_ROOT / "siglip"
    if (dest / "config.json").is_file() and any(dest.glob("*.safetensors")):
        print(f"[download_models] SigLIP present at {dest}")
        return
    print(f"[download_models] Fetching {SIGLIP_REPO} -> {dest}")
    _snapshot(SIGLIP_REPO, dest, None)


def ensure_cached(model_name: str) -> None:
    print(f"[download_models] Fetching {model_name} into the Hugging Face cache")
    _snapshot(model_name, None, None)


def main(model_name: str | None = None) -> int:
    """Fetch `model_name`, or the original SigLIP when none is given."""
    if model_name is None or model_name == SIGLIP_REPO:
        ensure_siglip()
    else:
        ensure_cached(model_name)
    print("[download_models] Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
