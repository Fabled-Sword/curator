"""The app's own Redis client, for the small markers and locks it keeps beside
Celery's broker data (download locks, queued-fetch markers, chain cursors)."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator

import redis

from ..config import get_config

log = logging.getLogger(__name__)

_client: redis.Redis | None = None


def app_redis() -> redis.Redis:
    """One client per worker process. Celery prefork forks before tasks run, so
    each process builds its own on first use; redis-py pools its connections."""
    global _client
    if _client is None:
        _client = redis.from_url(get_config().celery_broker_url)
    return _client


@contextlib.contextmanager
def single_flight(key: str, ttl: int, who: str) -> Iterator[bool]:
    """Hold the lock `key` for one run of some work; yields False when another
    run holds it, and the caller skips. When Redis can't be reached the work
    goes ahead unlocked, because a lost lock costs a duplicate run while a
    refused one would stop the work entirely. `ttl` is the work's hard time
    limit, so a worker killed while holding the lock frees it."""
    try:
        took = app_redis().set(key, 1, nx=True, ex=ttl)
    except redis.RedisError as exc:
        log.warning("lock %s unavailable, %s runs without it: %s", key, who, exc)
        took = True
    if not took:
        log.info("%s skipped: another run holds %s", who, key)
        yield False
        return
    try:
        yield True
    finally:
        try:
            app_redis().delete(key)
        except redis.RedisError as exc:
            log.warning("lock %s not released, it expires on its own: %s", key, exc)
