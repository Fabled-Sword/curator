"""Smoke task that confirms Celery routing works end-to-end."""

from ..celery_app import celery


@celery.task(name="backend.app.tasks.smoke.ping")
def ping(value: str = "pong") -> str:
    return value
