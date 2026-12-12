"""A GPU agent that fell back to the CPU reads as DEGRADED, not running.

Both runtimes fall back without raising, so a CPU-bound agent leases, works
and checks in exactly like a healthy one. On 2026-09-24 one had been doing so
since a driver update left a stale CDI spec; the only sign was a line in the
agent's own log. The agent now sends its startup report on every lease and
heartbeat, and the System view derives the state from it.
"""

from __future__ import annotations

from backend.app.api.gpu import _accel_detail, _vram_detail
from backend.app.api.system_health import _SEVERITY, _learned_state

GPU = {"torch": {"device": "cuda"}, "onnx": {"device": "cuda"}}
CPU = {
    "torch": {"device": "cpu"},
    "onnx": {"device": "cpu", "error": "cudaGetDeviceCount: unknown error (999)"},
}


def test_a_running_agent_on_the_gpu_is_ok():
    state, detail = _learned_state("GPU agent", "ok", 5, {"accel": GPU})
    assert state == "ok"
    assert detail == "GPU agent is running"


def test_a_running_agent_on_the_cpu_is_degraded_and_says_why():
    state, detail = _learned_state("GPU agent", "ok", 5, {"accel": CPU})
    assert state == "degraded"
    assert "onnx (cudaGetDeviceCount: unknown error (999))" in detail
    assert "torch (cpu)" in detail


def test_an_agent_that_never_reported_is_not_called_degraded():
    """An older agent build sends no `accel`: that is not-yet-known, not slow."""
    assert _learned_state("GPU agent", "ok", 5, {})[0] == "ok"


def test_stopped_outranks_degraded():
    """Whether a quiet agent is still running is the more urgent question."""
    state, _ = _learned_state("GPU agent", "down", 900, {"accel": CPU})
    assert state == "down"
    assert _SEVERITY["stale"] > _SEVERITY["degraded"] > _SEVERITY["unknown"]


def test_the_lease_keeps_only_a_bounded_report():
    """Written on every lease by a client the server does not control."""
    body = {"accel": {
        "torch": {"device": "cpu", "error": "x" * 5000, "extra": "dropped"},
        "onnx": "not a dict",
    }}
    kept = _accel_detail(body)["accel"]
    assert kept == {"torch": {"device": "cpu", "error": "x" * 200}}


def test_a_lease_without_a_report_adds_nothing():
    assert _accel_detail({}) == {}
    assert _accel_detail({"accel": None}) == {}


PAUSED = {
    "paused": True, "free_mb": 1500, "reserve_mb": 2048,
    "reason": "only 1500 MB of GPU memory free, under the 2048 MB kept for this computer",
}


def test_an_agent_paused_to_give_its_computer_the_gpu_back_is_degraded_and_says_why():
    """It keeps checking in while paused, so it would otherwise read as running
    while its queue sits still."""
    state, detail = _learned_state("GPU agent", "ok", 5, {"accel": GPU, "vram": PAUSED})
    assert state == "degraded"
    assert "paused to give the GPU back" in detail
    assert PAUSED["reason"] in detail


def test_an_agent_whose_guard_is_not_paused_is_running():
    vram = {**PAUSED, "paused": False, "reason": None}
    assert _learned_state("GPU agent", "ok", 5, {"accel": GPU, "vram": vram})[0] == "ok"


def test_the_lease_keeps_only_a_bounded_vram_report():
    body = {"vram": {"paused": "yes", "free_mb": "lots", "reserve_mb": 2048.4,
                     "reason": "y" * 1000, "extra": "dropped"}}
    kept = _vram_detail(body)["vram"]
    assert kept == {"paused": False, "free_mb": None, "reserve_mb": 2048, "reason": "y" * 240}
    assert _vram_detail({}) == {}


def test_an_agent_whose_card_cannot_run_a_family_is_degraded_and_says_which():
    vram = {"paused": False, "skipped": {"text": "the text reader cannot read a page"}}
    state, detail = _learned_state("GPU agent", "ok", 5, {"accel": GPU, "vram": vram})
    assert state == "degraded"
    assert "text jobs: the text reader cannot read a page" in detail


def test_the_lease_keeps_only_a_bounded_skip_list():
    body = {"vram": {"paused": False, "skipped": {"text": "z" * 999, "a": 1, "b": 2, "c": 3, "d": 4}}}
    skipped = _vram_detail(body)["vram"]["skipped"]
    assert len(skipped) == 4
    assert skipped["text"] == "z" * 240
