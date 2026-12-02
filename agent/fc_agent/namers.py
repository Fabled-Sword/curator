"""Character and series name guesses from anime taggers, for the 'names' task.

Each tagger runs on the whole picture and on each figure crop the server sent
with the job. Only character names and series names are kept; a tagger's
general tags (hair colour, clothing, pose) are thrown away. The server stores
the guesses apart from tags and only ever shows them as suggestions.

Models, by the id the server announces:
  - wd-eva02-large-v3 — SmilingWolf's WD EVA02-Large v3. Character names
    only; a series comes from the name's qualifier, as in
    `power_(chainsaw_man)`, which the server reads.
  - pixai-v0.9 — PixAI's tagger. Character names, and each character's
    series from its own character-to-series table.

⚠️ The imgutils names used here (get_wd14_tags, get_pixai_tags, their
model_name values and the cached-model helpers unload() clears) can drift
between dghs-imgutils releases. They are checked against dghs-imgutils 0.19.

imgutils downloads each model from Hugging Face on first use and caches it
under HF_HOME, as it does for CCIP.
"""
import logging

log = logging.getLogger("fc_agent.namers")

# Guesses below this confidence are dropped. Low on purpose: the server
# measures each tagger against the pictures you tagged and sets the bar it
# shows suggestions at from that, which needs the near-misses too.
FLOOR = 0.20
# The most character guesses kept per crop, strongest first.
PER_CROP = 5
# Figure crops are padded by this share of their size, so a tightly cropped
# figure keeps its hair and outline.
CROP_PAD = 0.10

WD = "wd-eva02-large-v3"
PIXAI = "pixai-v0.9"
KNOWN_MODELS = (WD, PIXAI)


def shape(model: str, characters: dict, series_of: dict | None = None,
          *, floor: float = FLOOR, per_crop: int = PER_CROP) -> list[dict]:
    """One crop's tagger output as guess rows.

    `characters` is {name: score}. `series_of` is {character name: [series]}
    when the tagger knows each character's series; a series scores as its
    strongest kept character. Rows carry model, name, category and score."""
    kept = sorted(
        ((str(n), float(s)) for n, s in characters.items() if float(s) >= floor),
        key=lambda ns: (-ns[1], ns[0]),
    )[:per_crop]
    rows = [{"model": model, "name": n, "category": "character", "score": s}
            for n, s in kept]
    series: dict[str, float] = {}
    for n, s in kept:
        for ip in (series_of or {}).get(n) or []:
            series[str(ip)] = max(series.get(str(ip), 0.0), s)
    rows += [{"model": model, "name": ip, "category": "copyright", "score": s}
             for ip, s in sorted(series.items(), key=lambda kv: (-kv[1], kv[0]))]
    return rows


def _run(model: str, image) -> list[dict]:
    if model == WD:
        from imgutils.tagging import get_wd14_tags

        chars = get_wd14_tags(
            image, model_name="EVA02_Large",
            general_threshold=1.0, character_threshold=FLOOR, fmt="character",
        )
        return shape(model, chars)
    if model == PIXAI:
        from imgutils.tagging import get_pixai_tags

        chars, series_of = get_pixai_tags(
            image, model_name="v0.9",
            thresholds={"character": FLOOR}, fmt=("character", "ips_mapping"),
        )
        return shape(model, chars, series_of)
    raise ValueError(f"unknown name model {model!r}")


def guess(image, figures: list[dict], models: list[str], crop) -> tuple[list[str], list[dict]]:
    """Guesses from each known model in `models`, for the whole picture and
    each figure ({region_id, bbox}). `crop(image, bbox, pad=...)` returns the
    figure's crop, or None when it is too small to read.

    Returns (models that ran, guesses). A model this build does not know is
    skipped, and left out of the first list so the server keeps whatever it
    guessed before."""
    ran = [m for m in models if m in KNOWN_MODELS]
    for m in models:
        if m not in KNOWN_MODELS:
            log.warning("name model %s is not in this agent build; skipped", m)
    crops = [(None, None, image)]
    for fig in figures:
        bbox = fig.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        c = crop(image, tuple(bbox), pad=CROP_PAD)
        if c is not None:
            crops.append((fig.get("region_id"), list(bbox), c))
    out = []
    for m in ran:
        for region_id, bbox, img in crops:
            for row in _run(m, img):
                out.append({**row, "region_id": region_id, "bbox": bbox})
    return ran, out


def unload() -> bool:
    """Drop the taggers' cached ONNX sessions so their VRAM can be reclaimed;
    the next names job loads them again. True when anything was cleared."""
    cleared = False
    try:
        from imgutils.tagging import pixai, wd14

        for fn in (wd14._get_wd14_model, pixai._open_onnx_model):
            if fn.cache_info().currsize:
                fn.cache_clear()
                cleared = True
    except Exception as exc:   # noqa: BLE001 — a renamed helper leaves them loaded
        log.warning("tagger models not unloaded: %s", exc)
    return cleared
