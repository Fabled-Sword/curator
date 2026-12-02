"""The cursor of a self-resuming task chain, kept in Redis.

A long job works in time-boxed chunks: each chunk enqueues the next with the id
it stopped after and records that id here. Celery redelivers a chunk killed by
a restart about an hour later, and by then the chain may have been started
again. A chunk whose start does not match the recorded cursor is that stale
copy, and stops rather than run a second chain beside the first.
"""

from __future__ import annotations

import logging

import redis

from ..services.redis_client import app_redis

log = logging.getLogger(__name__)


def set_cursor(key: str, after_id: int | None) -> None:
    """Record the id the chain's next chunk starts after; None ends the chain."""
    try:
        if after_id is None:
            app_redis().delete(key)
        else:
            app_redis().set(key, after_id)
    except redis.RedisError as exc:
        log.warning("chain cursor %s not recorded: %s", key, exc)


def chain_holds(key: str, after_id: int) -> bool:
    """Whether a chunk starting after `after_id` is the chain's current one. No
    cursor, or Redis out of reach, lets it run: a duplicate chunk only repeats
    work the first one has already done."""
    try:
        held = app_redis().get(key)
    except redis.RedisError:
        return True
    return held is None or int(held) == after_id
