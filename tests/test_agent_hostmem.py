"""The agent reports its own RAM and swap, and hands freed heap back."""
from agent.fc_agent import hostmem


def test_usage_reads_resident_and_swapped_memory(tmp_path):
    status = tmp_path / "status"
    status.write_text(
        "Name:\tuvicorn\nVmRSS:\t  524288 kB\nVmSwap:\t 7340032 kB\nThreads:\t14\n"
    )

    assert hostmem.usage(str(status)) == {"rss_mb": 512, "swap_mb": 7168}


def test_a_process_with_nothing_swapped_reports_zero_swap(tmp_path):
    status = tmp_path / "status"
    status.write_text("VmRSS:\t2048 kB\n")

    assert hostmem.usage(str(status)) == {"rss_mb": 2, "swap_mb": 0}


def test_an_unreadable_status_reports_nothing(tmp_path):
    assert hostmem.usage(str(tmp_path / "missing")) is None


def test_trim_without_glibc_reports_false(monkeypatch):
    monkeypatch.setattr(hostmem, "_malloc_trim", lambda: None)

    assert hostmem.trim() is False
