"""The app's own Redis client, for the small markers and locks it keeps beside
Celery's broker data (download locks, queued-fetch markers, chain cursors)."""

from __future__ import annotations

import redis

from ..config import get_config

_client: redis.Redis | None = None


def app_redis() -> redis.Redis:
    """One client per worker process. Celery prefork forks before tasks run, so
    each process builds its own on first use; redis-py pools its connections."""
    global _client
    if _client is None:
        _client = redis.from_url(get_config().celery_broker_url)
    return _client
