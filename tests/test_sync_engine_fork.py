"""A forked process never shares the parent's database connections."""

import os

from sqlalchemy import create_engine

from backend.app.tasks import _sync_engine


def test_a_forked_child_gets_its_own_connection_pool(monkeypatch):
    engine = create_engine("sqlite://")
    monkeypatch.setattr(_sync_engine, "_ENGINE", engine)
    parent_pool = engine.pool

    pid = os.fork()
    if pid == 0:
        os._exit(0 if _sync_engine._ENGINE.pool is not parent_pool else 1)
    _, status = os.waitpid(pid, 0)

    assert os.waitstatus_to_exitcode(status) == 0, "the child kept the parent's pool"
    assert engine.pool is parent_pool, "the parent's own pool must be left alone"


def test_a_process_that_never_opened_the_engine_has_nothing_to_drop(monkeypatch):
    monkeypatch.setattr(_sync_engine, "_ENGINE", None)
    _sync_engine.drop_inherited_connections()
