"""The agent's own host memory: how much it holds, and handing freed memory back.

Loading a model set stages its weights in host memory before they move to the
GPU, and a decoded video job holds dozens of full-size frames. When those are
freed, glibc keeps the pages in its heap for reuse rather than returning them
to the system. The process then holds gigabytes it is not using, which the
system eventually pushes out to swap. `trim()` hands those free pages back;
the worker calls it after unloading a model set and on its stats cadence.

Both functions are no-ops (False / None) where glibc or /proc is absent, so the
agent runs unchanged on any other platform.
"""
import ctypes
import ctypes.util
import logging

log = logging.getLogger("fc_agent.hostmem")

_libc = None
_libc_checked = False


def _malloc_trim():
    global _libc, _libc_checked
    if not _libc_checked:
        _libc_checked = True
        try:
            lib = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
            _libc = lib if hasattr(lib, "malloc_trim") else None
        except OSError:
            _libc = None
    return getattr(_libc, "malloc_trim", None)


def trim() -> bool:
    """Return the heap's free pages to the system. True when glibc did."""
    fn = _malloc_trim()
    if fn is None:
        return False
    try:
        return bool(fn(0))
    except Exception:   # noqa: BLE001 — a failed trim only leaves memory held
        log.debug("malloc_trim failed", exc_info=True)
        return False


def usage(path: str = "/proc/self/status") -> dict | None:
    """This process's resident and swapped memory in MB, or None if unreadable."""
    try:
        with open(path) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    kb = {}
    for line in lines:
        key, _, rest = line.partition(":")
        if key in ("VmRSS", "VmSwap"):
            parts = rest.split()
            if parts and parts[0].isdigit():
                kb[key] = int(parts[0])
    if "VmRSS" not in kb:
        return None
    return {
        "rss_mb": round(kb["VmRSS"] / 1024),
        "swap_mb": round(kb.get("VmSwap", 0) / 1024),
    }
