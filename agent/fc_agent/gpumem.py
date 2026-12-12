"""How the agent shares the GPU with the computer it runs on.

The agent runs on someone's own PC, beside a browser, a desktop and maybe a
game, and its job is to help without being noticed. Two things keep it that
way:

1. Every GPU session has a budget it cannot pass, and takes memory only as a
   model needs it. onnxruntime's defaults grow each session's memory pool in
   doubling chunks that are never given back, and for every new input size
   try each convolution method with its own working memory; on pictures of
   every size that filled a 12 GB card within minutes and crashed the
   desktop's browser. cuda_options() replaces both defaults and caps each
   session at the memory free when it opens, less the reserve and a margin
   (HEADROOM_MB), for the text reader (ocr.py passes it to RapidOCR) and the
   imgutils models (patch_imgutils()); cap_torch() caps torch's allocator the
   same way. Work
   that does not fit then fails inside the agent, with the reason, instead of
   taking memory the computer's own apps are using. On a small card (4–8 GB)
   that is the difference between a failed job and a crashed desktop.

2. The worker's VRAM guard (worker.Worker._vram_guard_loop) watches the card's
   free memory against the reserve, and pauses the agent when the computer
   needs it back. GUARD holds what it last decided, for the agent page and for
   the report sent to Fabled Curator (summary()).
"""
import logging

from . import gpu

log = logging.getLogger("fc_agent.gpumem")

MB = 1024 * 1024
# The least a session is allowed, so a model still loads on a nearly full
# card; the guard pauses the agent long before the card is that full.
MIN_SESSION_MB = 512

# VRAM to leave free for the rest of the computer; the worker sets it from
# its config and the agent page (Worker.set_vram_reserve).
RESERVE_MB = 2048.0

# How far short of the reserve a session's cap stops. An onnxruntime memory
# pool keeps what it has taken, so a session allowed right up to the reserve
# fills the card to that line and holds it there; the first memory another
# app then takes trips the VRAM guard, which pauses the agent and unloads
# every model, and the reader reloads only to fill the card again. Stopping
# short, the reader runs out of its own memory first and reloads in seconds
# (ocr.read), while the computer's apps keep room to grow.
HEADROOM_MB = 1024

CUDA_EP = "CUDAExecutionProvider"

# onnxruntime CUDA provider options: grow a memory pool by what is asked for,
# not by doubling it, and pick each convolution method by heuristic instead
# of benchmarking every method on every new input size.
CUDA_OPTIONS = {
    "arena_extend_strategy": "kSameAsRequested",
    "cudnn_conv_algo_search": "HEURISTIC",
}

# The VRAM guard's last decision: {"paused": bool, "free_mb", "reserve_mb",
# "reason"}, and "skipped": {family: why} for job families this card cannot
# run. Empty until the guard has looked at the card.
GUARD: dict = {}


def budget_mb(reading: dict | None = None) -> float | None:
    """How much GPU memory the agent may take now: what is free on the card
    less the reserve and HEADROOM_MB, at least MIN_SESSION_MB. None when the
    card cannot be read (no nvidia-smi), and then no cap is set."""
    g = reading if reading is not None else gpu.read_gpu()
    if not g or not g.get("mem_total_mb"):
        return None
    free = g["mem_total_mb"] - (g.get("mem_used_mb") or 0)
    return max(float(MIN_SESSION_MB), free - RESERVE_MB - HEADROOM_MB)


def cuda_options(reading: dict | None = None) -> dict:
    """onnxruntime CUDA provider options for a session opened now:
    CUDA_OPTIONS, and a gpu_mem_limit of budget_mb() so the session cannot
    take memory the computer's own apps are using."""
    opts = dict(CUDA_OPTIONS)
    budget = budget_mb(reading)
    if budget is not None:
        opts["gpu_mem_limit"] = int(budget * MB)
    return opts


def with_cuda_options(providers, reading: dict | None = None):
    """A providers list for onnxruntime.InferenceSession with cuda_options()
    on the CUDA provider. Names and (name, options) pairs are both accepted,
    as onnxruntime accepts them; options already given are kept over ours."""
    out = []
    for p in providers or []:
        if p == CUDA_EP:
            out.append((CUDA_EP, cuda_options(reading)))
        elif isinstance(p, tuple) and len(p) == 2 and p[0] == CUDA_EP:
            out.append((CUDA_EP, {**cuda_options(reading), **(p[1] or {})}))
        else:
            out.append(p)
    return out


def cap_torch(reading: dict | None = None) -> float | None:
    """Cap torch's GPU allocator (the picture embedder, the YOLO proposers,
    manga-ocr) at the card less the reserve, as a fraction of the card. The
    fraction is returned, or None when torch has no GPU or the card cannot be
    read."""
    g = reading if reading is not None else gpu.read_gpu()
    if not g or not g.get("mem_total_mb"):
        return None
    try:
        import torch

        if not torch.cuda.is_available():
            return None
        total = float(g["mem_total_mb"])
        fraction = min(1.0, max(0.1, (total - RESERVE_MB) / total))
        torch.cuda.set_per_process_memory_fraction(fraction, 0)
        return fraction
    except Exception as exc:   # noqa: BLE001 — an uncapped torch still runs
        log.warning("torch's GPU memory is not capped: %s", exc)
        return None


def release_torch_cache() -> None:
    """Give back the GPU memory torch holds cached but unused, so the free
    memory read next is what the card really has to spare."""
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:   # noqa: BLE001 — no torch or no GPU: nothing cached
        pass


def patch_imgutils() -> bool:
    """Make imgutils open its ONNX models (the figure detector, CCIP, the
    taggers) with CUDA_OPTIONS. imgutils builds each session itself with the
    provider names only, so its `InferenceSession` is wrapped to add the
    options. True when the wrap is in place.

    ⚠️ Relies on imgutils.utils.onnxruntime calling the module-level name
    `InferenceSession` (checked against dghs-imgutils 0.19)."""
    try:
        import onnxruntime
        from imgutils.utils import onnxruntime as iu_ort
    except Exception as exc:   # noqa: BLE001 — no imgutils: nothing to wrap
        log.warning("imgutils sessions keep onnxruntime's memory defaults: %s", exc)
        return False
    if getattr(iu_ort.InferenceSession, "_fc_gpumem", False):
        return True
    base = onnxruntime.InferenceSession

    def session(*args, providers=None, **kwargs):
        return base(*args, providers=with_cuda_options(providers), **kwargs)

    session._fc_gpumem = True
    iu_ort.InferenceSession = session
    return True


# The VRAM guard's timing. Free memory below the reserve first makes the agent
# give back what it can without stopping (the text reader's pools, torch's
# cache); still below it RELEASE_GRACE_SECONDS later, the agent pauses. It
# resumes once at least RESUME_MARGIN_MB more than the reserve is free and the
# pause has lasted its hold: PAUSE_MIN_SECONDS, doubling with each pause in a
# row up to PAUSE_MAX_SECONDS, so an agent that keeps filling the card is not
# loaded and unloaded every minute. CALM_RESET_SECONDS without a pause forgets
# the earlier ones.
RELEASE_GRACE_SECONDS = 4.0
RESUME_MARGIN_MB = 1024
PAUSE_MIN_SECONDS = 60.0
PAUSE_MAX_SECONDS = 1800.0
CALM_RESET_SECONDS = 1800.0


class Guard:
    """What the agent does about the card's free memory, decided from one
    reading at a time. step() returns "release", "pause", "resume" or None."""

    def __init__(self):
        self.paused = False
        self.hold = 0.0          # how long the current pause lasts at least
        self.pauses = 0          # pauses in a row (forgotten after a calm stretch)
        self._low_since: float | None = None
        self._paused_at = 0.0
        self._calm_since: float | None = None

    def step(self, free_mb: float | None, reserve_mb: float, now: float) -> str | None:
        if reserve_mb <= 0 or free_mb is None:
            # No reserve asked for, or no way to read the card: nothing to guard.
            self._low_since = None
            if self.paused:
                self.paused = False
                return "resume"
            return None
        if self.paused:
            if now - self._paused_at >= self.hold and free_mb >= reserve_mb + RESUME_MARGIN_MB:
                self.paused = False
                self._low_since = None
                self._calm_since = now
                return "resume"
            return None
        if free_mb >= reserve_mb:
            self._low_since = None
            if self._calm_since is None:
                self._calm_since = now
            elif now - self._calm_since >= CALM_RESET_SECONDS:
                self.pauses = 0
            return None
        self._calm_since = None
        if self._low_since is None:
            self._low_since = now
            return "release"
        if now - self._low_since < RELEASE_GRACE_SECONDS:
            return None
        self.pauses += 1
        self.hold = min(PAUSE_MAX_SECONDS, PAUSE_MIN_SECONDS * 2 ** (self.pauses - 1))
        self.paused = True
        self._paused_at = now
        return "pause"


def summary() -> dict | None:
    """The guard's state as Fabled Curator stores it, or None before the
    guard has looked at the card."""
    if not GUARD:
        return None
    return {
        "paused": bool(GUARD.get("paused")),
        "free_mb": GUARD.get("free_mb"),
        "reserve_mb": GUARD.get("reserve_mb"),
        "reason": GUARD.get("reason"),
        # Families this card cannot run within the memory it can spare: {family: why}.
        "skipped": dict(GUARD.get("skipped") or {}),
    }
