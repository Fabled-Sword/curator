"""Sign-in required: the gate every request passes before its route runs.

What it guards: every `/api/…` route, the library's files (`/content/…`) and
thumbnails (`/thumbs/…`). What it leaves open: the app's own page and its
assets (the page decides what to show a visitor who isn't signed in),
`/api/health` (the container's health check), the sign-in routes, and a share
link's routes under `/s/<token>/` (api/shared.py), where the token is the
permission and each route checks it.

A request passes when its session cookie belongs to a signed-in account, or,
on the GPU agent's paths only, when it carries the agent's bearer token. The
agent leases and submits work under `/api/gpu/jobs/…`, checks `/api/gpu/status`,
and fetches originals from `/content/…`. Its token opens nothing else.
Anything else gets `401 {"error": "sign_in_required"}`.

A signed-in account then needs the capability its route names
(capabilities.ROUTES): without it, `403 {"error": "not_allowed", "needs": …}`.
A path that matches no route goes on to its 404; a route with no entry in
the table is admin-only.

The signed-in account is `g.account` (an `auth.SignedIn`) for the route.

## Caching

A gallery page loads hundreds of thumbnails, each one a request through here.
So what a session token resolves to, the sign-in settings, and the agent's
token are each kept in this process for `_CACHE_SECONDS`. Signing out drops
the session at once in the process that handled it; elsewhere, a session that
was signed out, expired or disabled stops working within that time.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from quart import Quart, current_app, g, jsonify, request
from sqlalchemy import func, select

from . import capabilities
from .extensions import get_session
from .models import AppSetting, AuthSettings, UserAccount
from .services import auth, proxy

log = logging.getLogger(__name__)

SESSION_COOKIE = "curator_session"
_CACHE_SECONDS = 30
_CACHE_MAX = 2000

_OPEN_API = frozenset({
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/auth/register",
    "/api/auth/invite",
})
_AGENT_PREFIXES = ("/api/gpu/jobs/", "/content/")
_AGENT_EXACT = frozenset({"/api/gpu/status"})
_AGENT_TOKEN_KEY = "gpu_agent_token"


@dataclass(frozen=True)
class SignInSettings:
    session_days: int
    trusted_proxy_hops: int
    setup_window_minutes: int


_settings_cache: tuple[SignInSettings, float] | None = None
_session_cache: dict[str, tuple[auth.SignedIn | None, float]] = {}
_agent_cache: tuple[str | None, float] | None = None


def clear_caches() -> None:
    """Forget everything cached here (tests, and a changed setting)."""
    global _settings_cache, _agent_cache
    _settings_cache = None
    _agent_cache = None
    _session_cache.clear()


def forget_session(token: str | None) -> None:
    if token:
        _session_cache.pop(token, None)


async def sign_in_settings(session) -> SignInSettings:
    global _settings_cache
    now = time.monotonic()
    if _settings_cache is not None and _settings_cache[1] > now:
        return _settings_cache[0]
    row = await AuthSettings.load(session)
    value = SignInSettings(row.session_days, row.trusted_proxy_hops, row.setup_window_minutes)
    _settings_cache = (value, now + _CACHE_SECONDS)
    return value


async def current_account(session, token: str | None) -> auth.SignedIn | None:
    """The account behind a session cookie's token, cached briefly."""
    if not token:
        return None
    now = time.monotonic()
    hit = _session_cache.get(token)
    if hit is not None and hit[1] > now:
        return hit[0]
    settings = await sign_in_settings(session)
    account = await auth.resolve_session(session, token, days=settings.session_days)
    if len(_session_cache) >= _CACHE_MAX:
        _session_cache.clear()
    _session_cache[token] = (account, now + _CACHE_SECONDS)
    return account


async def _agent_token(session) -> str | None:
    global _agent_cache
    now = time.monotonic()
    if _agent_cache is not None and _agent_cache[1] > now:
        return _agent_cache[0]
    value = (await session.execute(
        select(AppSetting.value).where(AppSetting.key == _AGENT_TOKEN_KEY)
    )).scalar_one_or_none()
    _agent_cache = (value, now + _CACHE_SECONDS)
    return value


def _is_agent_path(path: str) -> bool:
    return path in _AGENT_EXACT or path.startswith(_AGENT_PREFIXES)


def _guarded(path: str) -> bool:
    if path in _OPEN_API:
        return False
    return (
        path == "/api" or path.startswith("/api/")
        or path.startswith("/content/") or path.startswith("/thumbs/")
    )


async def require_sign_in():
    """before_request: let the request through, or answer 401."""
    path = request.path
    if not _guarded(path):
        return None
    async with get_session() as session:
        account = await current_account(session, request.cookies.get(SESSION_COOKIE))
        if account is not None:
            g.account = account
            return _check_capability(account)
        header = request.headers.get("Authorization", "")
        if _is_agent_path(path) and header.startswith("Bearer "):
            stored = await _agent_token(session)
            if stored and secrets.compare_digest(header[7:].strip(), stored):
                return None
    return jsonify({"error": "sign_in_required"}), 401


# A year, the usual HSTS lifetime. Sent only on a request that arrived over
# HTTPS (proxy.is_https), so an install reached over plain HTTP never gets it
# and keeps working.
_HSTS = "max-age=31536000"


async def add_https_headers(response):
    """after_request: Strict-Transport-Security on a request the connection or
    the trusted proxy says is HTTPS. Curator never redirects to HTTPS.

    A plain request with no forwarding header can't be HTTPS, so it skips the
    settings lookup."""
    if request.scheme != "https" and not request.headers.get("X-Forwarded-Proto"):
        return response
    async with get_session() as session:
        settings = await sign_in_settings(session)
    if proxy.is_https(settings.trusted_proxy_hops):
        response.headers["Strict-Transport-Security"] = _HSTS
    return response


def _check_capability(account: auth.SignedIn):
    endpoint = request.endpoint
    if endpoint is None:
        return None  # no such route: its 404 follows
    # A route missing from the table is admin-only until it is declared
    # (and tests/test_capabilities.py fails until then).
    needed = capabilities.ROUTES.get(endpoint, capabilities.ADMIN)
    if needed == capabilities.OPEN:
        return None
    if capabilities.allows(account.role, account.can_tag, needed):
        return None
    return jsonify({"error": "not_allowed", "needs": needed}), 403


# --- the first account --------------------------------------------------------


def started_at(app: Quart) -> datetime:
    return app.config["CURATOR_STARTED_AT"]


async def setup_state(session) -> dict:
    """Whether the first account still has to be made, and until when it can
    be: `needed` while no account exists, `open` while that is so and the
    setup window since this start hasn't ended."""
    settings = await sign_in_settings(session)
    count = (await session.execute(select(func.count(UserAccount.id)))).scalar_one()
    deadline = started_at(current_app) + timedelta(minutes=settings.setup_window_minutes)
    needed = count == 0
    return {
        "needed": needed,
        "open": needed and datetime.now(UTC) < deadline,
        "closes_at": deadline.isoformat() if needed else None,
        "window_minutes": settings.setup_window_minutes,
    }


async def announce_setup_window(app: Quart) -> None:
    """before_serving: when no account exists yet, say in the log until when
    the first one can be made, and again when that time has passed. This is
    the one moment Curator accepts an account from anyone who can reach it,
    so it should never pass unnoticed."""
    try:
        async with get_session() as session:
            row = await AuthSettings.load(session)
            count = (await session.execute(select(func.count(UserAccount.id)))).scalar_one()
    except Exception:  # noqa: BLE001 — the log line must never stop the app starting
        log.exception("could not check whether a first account is needed")
        return
    if count:
        return
    deadline = started_at(app) + timedelta(minutes=row.setup_window_minutes)
    log.warning(
        "No account exists yet. Open Curator in a browser and create the first "
        "account (it becomes the admin) before %s UTC. After that, restart "
        "Curator to get another %d minutes.",
        deadline.strftime("%H:%M"), row.setup_window_minutes,
    )

    async def _lapse():
        await asyncio.sleep(max(0.0, (deadline - datetime.now(UTC)).total_seconds()))
        try:
            async with get_session() as session:
                left = (await session.execute(select(func.count(UserAccount.id)))).scalar_one()
        except Exception:  # noqa: BLE001
            return
        if not left:
            log.warning(
                "The time for creating the first account has passed. Restart "
                "Curator to open it again for %d minutes.", row.setup_window_minutes,
            )

    app.config["CURATOR_SETUP_LAPSE_TASK"] = asyncio.get_running_loop().create_task(_lapse())
