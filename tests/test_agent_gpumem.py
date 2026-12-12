"""The agent shares the GPU with the computer it runs on: every GPU session is
capped at what the card can spare less the reserve, and the VRAM guard pauses
the agent while the computer's own apps need the memory back."""
import pytest

from agent.fc_agent import gpumem

CUDA, CPU = "CUDAExecutionProvider", "CPUExecutionProvider"
MB = 1024 * 1024


@pytest.fixture(autouse=True)
def _reserve(monkeypatch):
    monkeypatch.setattr(gpumem, "RESERVE_MB", 2048.0)


def test_a_cuda_session_takes_memory_as_needed_and_no_more_than_the_card_can_spare():
    card = {"mem_total_mb": 12288, "mem_used_mb": 4096}
    providers = gpumem.with_cuda_options([CUDA, CPU], reading=card)
    assert providers[1] == CPU
    name, opts = providers[0]
    assert name == CUDA
    assert opts["arena_extend_strategy"] == "kSameAsRequested"
    assert opts["cudnn_conv_algo_search"] == "HEURISTIC"
    # 8192 MB free, less the 2048 MB reserve and the headroom short of it, so
    # the session's own pool can never fill the card to the reserve line.
    assert opts["gpu_mem_limit"] == (8192 - 2048 - gpumem.HEADROOM_MB) * MB


def test_a_small_busy_card_still_gives_a_session_its_floor():
    card = {"mem_total_mb": 4096, "mem_used_mb": 3500}
    assert gpumem.budget_mb(card) == gpumem.MIN_SESSION_MB


def test_an_unreadable_card_sets_no_cap():
    assert gpumem.budget_mb({}) is None
    assert "gpu_mem_limit" not in gpumem.cuda_options({})


def test_options_a_caller_already_chose_are_kept():
    card = {"mem_total_mb": 12288, "mem_used_mb": 0}
    (_name, opts), = gpumem.with_cuda_options([(CUDA, {"device_id": 1})], reading=card)
    assert opts["device_id"] == 1
    assert opts["arena_extend_strategy"] == "kSameAsRequested"


def test_the_guard_gives_memory_back_first_then_pauses_then_resumes_after_its_hold():
    g = gpumem.Guard()
    assert g.step(5000, 2048, 0) is None                      # plenty free
    assert g.step(1500, 2048, 10) == "release"                # below: give back first
    assert g.step(1500, 2048, 12) is None                     # still in the grace
    assert g.step(1500, 2048, 10 + gpumem.RELEASE_GRACE_SECONDS) == "pause"
    assert g.paused and g.hold == gpumem.PAUSE_MIN_SECONDS
    t = 10 + gpumem.RELEASE_GRACE_SECONDS
    assert g.step(9000, 2048, t + 5) is None                  # memory back, hold not over
    assert g.step(2100, 2048, t + g.hold) is None             # hold over, not enough back
    assert g.step(2048 + gpumem.RESUME_MARGIN_MB, 2048, t + g.hold) == "resume"
    assert not g.paused


def test_each_pause_in_a_row_lasts_twice_as_long_up_to_the_cap():
    g = gpumem.Guard()
    now = 0.0
    holds = []
    for _ in range(8):
        g.step(100, 2048, now)
        now += gpumem.RELEASE_GRACE_SECONDS
        assert g.step(100, 2048, now) == "pause"
        holds.append(g.hold)
        now += g.hold
        assert g.step(9000, 2048, now) == "resume"
    assert holds[:3] == [gpumem.PAUSE_MIN_SECONDS * k for k in (1, 2, 4)]
    assert max(holds) == gpumem.PAUSE_MAX_SECONDS


def test_a_calm_stretch_forgets_earlier_pauses():
    g = gpumem.Guard()
    g.step(100, 2048, 0)
    g.step(100, 2048, gpumem.RELEASE_GRACE_SECONDS)
    g.step(9000, 2048, 1000)                                  # resume
    g.step(9000, 2048, 1001)
    g.step(9000, 2048, 1001 + gpumem.CALM_RESET_SECONDS)
    assert g.pauses == 0


def test_no_reserve_means_no_guard():
    g = gpumem.Guard()
    g.step(100, 2048, 0)
    g.step(100, 2048, gpumem.RELEASE_GRACE_SECONDS)
    assert g.paused
    assert g.step(100, 0, 100) == "resume"
    assert g.step(100, 0, 200) is None
