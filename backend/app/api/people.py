"""The admin's People page: accounts, groups and invites.

- `GET /api/people` lists the accounts (with their last sign-in) and the
  invites still waiting to be used.
- `PATCH /api/people/<id>` `{role?, can_tag?, disabled?}` changes an account.
  `can_tag: null` lets the role decide. The last admin who can sign in can't
  be demoted or disabled, and nobody can disable themselves.
- `POST /api/people/<id>/password` `{password}` sets a new password and signs
  the account out everywhere.
- `POST /api/people/invites` `{role, days, group_ids?}` makes an invite. The answer holds
  its token, the only time it is readable; the page turns it into a link.
  `group_ids` (optional) names the groups the new account joins.
- `DELETE /api/people/invites/<id>` withdraws an invite.
- `POST /api/people/groups` `{name}` makes a group; `PATCH
  /api/people/groups/<id>` `{name}` renames it; `DELETE` deletes it (its
  members keep their accounts). `PUT /api/people/groups/<id>/members`
  `{user_ids}` sets exactly who is in it. `GET /api/people` lists the groups
  with their members' ids.
- `GET /api/people/directory` (editors too, for sharing): every account that
  can sign in, by name, and every group, with ids and names only.
- `GET /api/people/releases`: what viewers can see. Every released artist,
  collection and post, with who it is released to and from when, and how
  many pictures are kept from viewers (services/viewer_home.py).
- `GET /api/people/sign-in` reads the trusted proxy hop count, with what
  this request shows: how many proxies it came through and the address
  Curator sees for it. `PATCH` `{trusted_proxy_hops}` sets the count (0 to
  MAX_PROXY_HOPS).

An account changed here gets its new rights on its next request, or within
gate._CACHE_SECONDS on another server process.
"""

from __future__ import annotations

from quart import Blueprint, g, jsonify, request
from sqlalchemy import delete, func, select

from ..extensions import get_session
from ..gate import clear_caches
from ..models import AccountGroup, AuthSettings, UserAccount, UserInvite
from ..services import auth, groups, proxy, viewer_home
from .auth import _account_json

people_bp = Blueprint("people", __name__, url_prefix="/api/people")

MAX_PROXY_HOPS = 5


def _iso(value):
    return value.isoformat() if value else None


def _person(account: UserAccount) -> dict:
    return {
        **_account_json(account),
        "disabled": account.disabled,
        "created_at": _iso(account.created_at),
        "last_signed_in_at": _iso(account.last_signed_in_at),
    }


def _invite(invite: UserInvite, group_ids: list[int]) -> dict:
    return {
        "id": invite.id, "role": invite.role, "group_ids": group_ids,
        "created_at": _iso(invite.created_at), "expires_at": _iso(invite.expires_at),
    }


def _invalid(exc: auth.AccountError):
    return jsonify({"error": "invalid", "detail": str(exc)}), 400


@people_bp.route("", methods=["GET"])
async def list_people():
    async with get_session() as session:
        accounts = (await session.execute(
            select(UserAccount).order_by(UserAccount.created_at, UserAccount.id)
        )).scalars().all()
        invites = (await session.execute(
            select(UserInvite)
            .where(UserInvite.used_at.is_(None), UserInvite.expires_at > auth.now())
            .order_by(UserInvite.created_at)
        )).scalars().all()
        invite_groups = await groups.invite_group_ids(session, [i.id for i in invites])
        return jsonify({
            "accounts": [_person(a) for a in accounts],
            "invites": [_invite(i, invite_groups[i.id]) for i in invites],
            "invite_days": list(auth.INVITE_DAYS),
            "groups": await groups.list_groups(session),
        })


@people_bp.route("/releases", methods=["GET"])
async def releases_summary():
    """What viewers can see: every released artist, collection and post with
    who it is released to and from when, and how many pictures are kept."""
    async with get_session() as session:
        return jsonify(await viewer_home.releases_summary(session))


@people_bp.route("/directory", methods=["GET"])
async def directory():
    async with get_session() as session:
        accounts = (await session.execute(
            select(UserAccount.id, UserAccount.username)
            .where(UserAccount.disabled.is_(False))
            .order_by(func.lower(UserAccount.username))
        )).all()
        group_rows = (await session.execute(
            select(AccountGroup.id, AccountGroup.name).order_by(func.lower(AccountGroup.name))
        )).all()
    return jsonify({
        "accounts": [{"id": i, "username": n} for i, n in accounts],
        "groups": [{"id": i, "name": n} for i, n in group_rows],
    })


@people_bp.route("/<int:account_id>", methods=["PATCH"])
async def update_person(account_id: int):
    body = await request.get_json(silent=True) or {}
    changes = {}
    if "role" in body:
        changes["role"] = body["role"]
    if "can_tag" in body:
        if body["can_tag"] not in (True, False, None):
            return jsonify({"error": "can_tag must be true, false or null"}), 400
        changes["can_tag"] = body["can_tag"]
    if "disabled" in body:
        if not isinstance(body["disabled"], bool):
            return jsonify({"error": "disabled must be true or false"}), 400
        changes["disabled"] = body["disabled"]
    async with get_session() as session:
        account = await session.get(UserAccount, account_id)
        if account is None:
            return jsonify({"error": "not_found"}), 404
        try:
            await auth.change_account(session, account, by=g.account.id, **changes)
        except auth.AccountError as exc:
            return _invalid(exc)
        await session.commit()
        out = _person(account)
    clear_caches()
    return jsonify({"account": out})


@people_bp.route("/<int:account_id>/password", methods=["POST"])
async def reset_password(account_id: int):
    body = await request.get_json(silent=True) or {}
    password = body.get("password")
    if not isinstance(password, str):
        return jsonify({"error": "password is required"}), 400
    async with get_session() as session:
        account = await session.get(UserAccount, account_id)
        if account is None:
            return jsonify({"error": "not_found"}), 404
        try:
            await auth.set_password(session, account, password)
        except auth.AccountError as exc:
            return _invalid(exc)
        await session.commit()
    clear_caches()
    return jsonify({"ok": True})


@people_bp.route("/invites", methods=["POST"])
async def create_invite():
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        try:
            group_ids = await groups.check_group_ids(session, body.get("group_ids", []))
            invite, token = await auth.create_invite(
                session, role=body.get("role"), days=body.get("days"), by=g.account.id,
            )
        except auth.AccountError as exc:
            return _invalid(exc)
        await groups.set_invite_groups(session, invite.id, group_ids)
        await session.commit()
        return jsonify({"invite": _invite(invite, group_ids), "token": token}), 201


@people_bp.route("/invites/<int:invite_id>", methods=["DELETE"])
async def revoke_invite(invite_id: int):
    async with get_session() as session:
        await session.execute(
            delete(UserInvite).where(UserInvite.id == invite_id, UserInvite.used_at.is_(None))
        )
        await session.commit()
    return "", 204


@people_bp.route("/groups", methods=["POST"])
async def create_group():
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        try:
            group = await groups.create_group(session, body.get("name"))
        except auth.AccountError as exc:
            return _invalid(exc)
        await session.commit()
        return jsonify({"group": groups.group_json(group, [])}), 201


@people_bp.route("/groups/<int:group_id>", methods=["PATCH"])
async def rename_group(group_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        group = await session.get(AccountGroup, group_id)
        if group is None:
            return jsonify({"error": "not_found"}), 404
        try:
            await groups.rename_group(session, group, body.get("name"))
        except auth.AccountError as exc:
            return _invalid(exc)
        await session.commit()
        return jsonify({"group": groups.group_json(
            group, await groups.members_of(session, group.id),
        )})


@people_bp.route("/groups/<int:group_id>", methods=["DELETE"])
async def delete_group(group_id: int):
    async with get_session() as session:
        await session.execute(delete(AccountGroup).where(AccountGroup.id == group_id))
        await session.commit()
    clear_caches()
    return "", 204


@people_bp.route("/groups/<int:group_id>/members", methods=["PUT"])
async def set_group_members(group_id: int):
    body = await request.get_json(silent=True) or {}
    async with get_session() as session:
        group = await session.get(AccountGroup, group_id)
        if group is None:
            return jsonify({"error": "not_found"}), 404
        try:
            await groups.set_members(session, group, body.get("user_ids"))
        except auth.AccountError as exc:
            return _invalid(exc)
        await session.commit()
        out = groups.group_json(group, await groups.members_of(session, group.id))
    clear_caches()
    return jsonify({"group": out})


def _proxy_json(hops: int) -> dict:
    return {
        "trusted_proxy_hops": hops,
        "max_proxy_hops": MAX_PROXY_HOPS,
        "this_request": {
            "proxies": proxy.proxies_seen(),
            "address": proxy.client_ip(hops),
            "https": proxy.is_https(hops),
        },
    }


@people_bp.route("/sign-in", methods=["GET"])
async def get_sign_in():
    async with get_session() as session:
        settings = await AuthSettings.load(session)
        return jsonify(_proxy_json(settings.trusted_proxy_hops))


@people_bp.route("/sign-in", methods=["PATCH"])
async def update_sign_in():
    body = await request.get_json(silent=True) or {}
    hops = body.get("trusted_proxy_hops")
    if isinstance(hops, bool) or not isinstance(hops, int) or not 0 <= hops <= MAX_PROXY_HOPS:
        return jsonify({
            "error": "invalid",
            "detail": f"trusted_proxy_hops must be a whole number from 0 to {MAX_PROXY_HOPS}",
        }), 400
    async with get_session() as session:
        settings = await AuthSettings.load(session)
        settings.trusted_proxy_hops = hops
        await session.commit()
    clear_caches()
    return jsonify(_proxy_json(hops))
