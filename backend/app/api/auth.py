"""Sign in, sign out, and who is signed in.

- `POST /api/auth/login` `{username, password}` sets the session cookie.
- `POST /api/auth/logout` ends the session and clears the cookie.
- `GET /api/auth/me` returns `{"account": {...} | null, "setup": {...}}`.
  `setup.needed` is true while no account exists; `setup.open` while the
  first one can still be made (gate.setup_state).
- `POST /api/auth/register` `{username, password}` makes the first account,
  as admin, and signs it in. It is refused once any account exists, and
  after the setup window since the last start has passed. With `invite` (an
  invite link's token) it makes the account that invite is for, with its
  role, and spends the invite.
- `GET /api/auth/invite?token=` says whether an invite link still works and
  for which role, for the page that opens it.
- `POST /api/auth/setup-guide/done` records that an admin finished or skipped
  the guided setup; `me` reports `setup.guide_pending` to admins until then.
- `POST /api/auth/password` `{current, password}` changes the signed-in
  account's own password and signs it out everywhere else.

The cookie is HttpOnly and SameSite=Lax, and Secure only when the request
arrived over HTTPS (services/proxy.py). Curator serves plain HTTP on a LAN,
where a Secure cookie would never be sent back.

Failed sign-ins are limited per client address: after `_MAX_FAILURES` within
`_FAILURE_WINDOW_SECONDS`, the address is refused until the window ends. Each
check costs a deliberately slow hash, so unlimited tries would be a way both to
guess passwords and to tie up the server.
"""

from __future__ import annotations

from quart import Blueprint, g, jsonify, request
from sqlalchemy import func, select, text

from ..capabilities import capabilities_of
from ..extensions import get_session
from ..gate import (
    SESSION_COOKIE,
    clear_caches,
    current_account,
    forget_session,
    setup_state,
    sign_in_settings,
)
from ..models import AuthSettings, UserAccount
from ..services import auth, proxy
from ..services.redis_client import app_redis

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")

_MAX_FAILURES = 10
_FAILURE_WINDOW_SECONDS = 15 * 60


def _failure_key(address: str) -> str:
    return f"auth:signin-failures:{address}"


def _too_many(address: str) -> bool:
    count = app_redis().get(_failure_key(address))
    return count is not None and int(count) >= _MAX_FAILURES


def _note_failure(address: str) -> None:
    r = app_redis()
    key = _failure_key(address)
    if r.incr(key) == 1:
        r.expire(key, _FAILURE_WINDOW_SECONDS)


def _account_json(account) -> dict:
    return {
        "id": account.id, "username": account.username,
        "role": account.role, "can_tag": account.can_tag,
        "capabilities": sorted(capabilities_of(account.role, account.can_tag)),
    }


@auth_bp.route("/login", methods=["POST"])
async def login():
    body = await request.get_json(silent=True) or {}
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({"error": "username and password are required"}), 400
    async with get_session() as session:
        settings = await sign_in_settings(session)
        address = proxy.client_ip(settings.trusted_proxy_hops)
        if _too_many(address):
            return jsonify({
                "error": "too_many_attempts",
                "detail": "Too many failed sign-ins from here. Try again in 15 minutes.",
            }), 429
        account = await auth.authenticate(session, username, password)
        if account is None:
            _note_failure(address)
            return jsonify({
                "error": "wrong_credentials",
                "detail": "That username and password don't match an account.",
            }), 401
        token = await auth.start_session(session, account, days=settings.session_days)
        await session.commit()
        out = _account_json(account)
    return _signed_in(out, token, settings)


def _signed_in(account: dict, token: str, settings):
    resp = jsonify({"account": account})
    resp.set_cookie(
        SESSION_COOKIE, token, max_age=settings.session_days * 86400,
        httponly=True, samesite="Lax", path="/",
        secure=proxy.is_https(settings.trusted_proxy_hops),
    )
    return resp


# Taken inside the registering transaction, so two first registrations
# arriving together run one after the other and the second finds an account.
_FIRST_ACCOUNT_LOCK = 704901


@auth_bp.route("/register", methods=["POST"])
async def register():
    body = await request.get_json(silent=True) or {}
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({"error": "username and password are required"}), 400
    if body.get("invite") is not None:
        return await _join(body["invite"], username, password)
    async with get_session() as session:
        settings = await sign_in_settings(session)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:k)"), {"k": _FIRST_ACCOUNT_LOCK},
        )
        count = (await session.execute(select(func.count(UserAccount.id)))).scalar_one()
        if count:
            return jsonify({
                "error": "registration_closed",
                "detail": "Curator already has an account. Ask an admin for an invite.",
            }), 403
        state = await setup_state(session)
        if not state["open"]:
            return jsonify({
                "error": "setup_window_closed",
                "detail": (
                    "The time for creating the first account has passed. Restart "
                    f"Curator, then create it within {state['window_minutes']} minutes."
                ),
            }), 403
        try:
            account = await auth.create_account(
                session, username=username, password=password, role="admin",
            )
        except auth.AccountError as exc:
            return jsonify({"error": "invalid", "detail": str(exc)}), 400
        await auth.adopt_unowned(session, account)
        token = await auth.start_session(session, account, days=settings.session_days)
        await session.commit()
        out = _account_json(account)
    clear_caches()
    return _signed_in(out, token, settings)


async def _join(invite: object, username: str, password: str):
    """Make the account an invite link is for, and sign it in."""
    async with get_session() as session:
        settings = await sign_in_settings(session)
        try:
            account = await auth.join_with_invite(
                session, invite if isinstance(invite, str) else None,
                username=username, password=password,
            )
        except auth.AccountError as exc:
            return jsonify({"error": "invalid", "detail": str(exc)}), 400
        token = await auth.start_session(session, account, days=settings.session_days)
        await session.commit()
        out = _account_json(account)
    return _signed_in(out, token, settings)


@auth_bp.route("/invite", methods=["GET"])
async def invite_info():
    async with get_session() as session:
        invite = await auth.open_invite(session, request.args.get("token"))
        if invite is None:
            return jsonify({
                "error": "invite_unusable",
                "detail": "This invite has been used or has expired. Ask for a new one.",
            }), 404
        return jsonify({"role": invite.role, "expires_at": invite.expires_at.isoformat()})


@auth_bp.route("/password", methods=["POST"])
async def change_password():
    body = await request.get_json(silent=True) or {}
    current, password = body.get("current"), body.get("password")
    if not isinstance(current, str) or not isinstance(password, str):
        return jsonify({"error": "current and password are required"}), 400
    token = request.cookies.get(SESSION_COOKIE)
    async with get_session() as session:
        account = await session.get(UserAccount, g.account.id)
        if account is None or not auth.verify_password(current, account.password_hash):
            return jsonify({
                "error": "wrong_credentials", "detail": "Your current password is wrong.",
            }), 400
        try:
            await auth.set_password(session, account, password, keep_token=token)
        except auth.AccountError as exc:
            return jsonify({"error": "invalid", "detail": str(exc)}), 400
        await session.commit()
    clear_caches()
    return jsonify({"ok": True})


@auth_bp.route("/logout", methods=["POST"])
async def logout():
    token = request.cookies.get(SESSION_COOKIE)
    async with get_session() as session:
        await auth.end_session(session, token)
        await session.commit()
    forget_session(token)
    resp = jsonify({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@auth_bp.route("/me", methods=["GET"])
async def me():
    async with get_session() as session:
        account = await current_account(session, request.cookies.get(SESSION_COOKIE))
        setup = await setup_state(session)
        if account is not None and account.role == "admin":
            # Only an admin is shown the guided setup, so only an admin is told.
            settings = await AuthSettings.load(session)
            setup["guide_pending"] = settings.setup_guide_done_at is None
    return jsonify({"account": _account_json(account) if account else None, "setup": setup})


@auth_bp.route("/setup-guide/done", methods=["POST"])
async def finish_setup_guide():
    """The admin finished or skipped the guided setup; it isn't shown again.
    Everything in it stays in Settings."""
    async with get_session() as session:
        settings = await AuthSettings.load(session)
        if settings.setup_guide_done_at is None:
            settings.setup_guide_done_at = auth.now()
            await session.commit()
    clear_caches()
    return jsonify({"ok": True})
