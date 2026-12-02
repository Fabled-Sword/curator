"""Process-level sync engine for Celery task modules.

Each process owns one engine, created lazily on first use and reused for the
rest of its life, so a high-fire-rate task such as ``import_media_file`` holds
a handful of Postgres connections rather than opening one per call.

A forked child starts with a fresh connection pool. A lane's main process
opens the engine before its pool processes exist (the download lane's boot
recovery, for one), and the lane sizer forks new pool processes from it later.
Each of those children would otherwise inherit the parent's pooled
connections, and several processes writing to one Postgres socket at once
corrupt it: "server closed the connection unexpectedly", "connection in
transaction status INTRANS", and a lane that stops taking work.
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from ..config import get_config

_ENGINE = None
_SESSIONMAKER = None


def sync_session_factory():
    """Return a process-wide ``sessionmaker`` bound to a single engine."""
    global _ENGINE, _SESSIONMAKER
    if _SESSIONMAKER is None:
        cfg = get_config()
        _ENGINE = create_engine(
            cfg.database_url_sync,
            future=True,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_recycle=300,
        )
        _SESSIONMAKER = sessionmaker(_ENGINE, expire_on_commit=False)
    return _SESSIONMAKER


def get_sync_engine():
    """The process-wide sync Engine — for raw work that needs a connection
    directly (e.g. AUTOCOMMIT VACUUM, which can't run inside a transaction)."""
    sync_session_factory()  # ensure _ENGINE is initialized
    return _ENGINE


def drop_inherited_connections() -> None:
    """Give a just-forked child its own empty pool.

    ``close=False`` leaves the parent's connections open: closing them here
    would send a terminate down sockets the parent is still using.
    """
    if _ENGINE is not None:
        _ENGINE.dispose(close=False)


os.register_at_fork(after_in_child=drop_inherited_connections)
