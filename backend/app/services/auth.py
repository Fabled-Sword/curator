"""Accounts and sign-in: password hashes, session tokens, and invites' tokens.

## Passwords

Hashed with scrypt from the standard library, stored as
`scrypt$<n>$<r>$<p>$<salt>$<hash>` (base64 salt and hash), so the cost can be
raised later and old hashes still check. Checking a password for an unknown
username still runs one hash, so how long a sign-in takes doesn't tell anyone
whether the account exists.

## Sessions

Signing in makes a random 256-bit token. The browser keeps it in a cookie; the
database keeps only its SHA-256, so the database alone can't sign anyone in. A
session lasts `AuthSettings.session_days` from its last use, and using it
extends that (at most once an hour, so browsing doesn't write a row on every
request).

## People

An admin changes accounts here: role, the tagging switch, disabling, and
resetting a password. Disabling an account or changing its password ends its
sessions. The last admin who can sign in can't be demoted or disabled, so the
install always keeps someone who can run it.

## Invites

An invite is a link an admin hands someone, for one account with a chosen
role and any groups to join, until it expires. Like a session, only its
token's SHA-256 is stored and the link is shown once. Spending it is one
conditional update, so two people opening the same link make one account
between them.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, insert, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    ROLES,
    Collection,
    SavedSearch,
    UserAccount,
    UserInvite,
    UserSession,
    account_group_member,
    user_invite_group,
)

# scrypt cost: 2**15 with r=8 uses 32 MiB and about 0.1 s per check, which
# keeps a guessed password expensive without making sign-in feel slow.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 64 * 1024 * 1024
_DKLEN = 32

MIN_PASSWORD_LENGTH = 8
USERNAME_MAX = 64
# How stale last_seen_at may get before a request refreshes it and the expiry.
_TOUCH_EVERY = timedelta(hours=1)
# How long an invite may be made to last, in days.
INVITE_DAYS = (1, 7, 30)
# Taken while an account's role or disabled flag changes, so two admins
# demoting each other at once can't leave the install with none.
_ADMIN_CHANGE_LOCK = 704902


class AccountError(ValueError):
    """An account can't be made or changed as asked; the message says why."""


@dataclass(frozen=True)
class SignedIn:
    """The account behind a request's session."""

    id: int
    username: str
    role: str
    can_tag: bool | None


def now() -> datetime:
    return datetime.now(UTC)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=_DKLEN,
    )
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(
            password.encode("utf-8"), salt=base64.b64decode(salt),
            n=int(n), r=int(r), p=int(p), maxmem=_MAXMEM, dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


@functools.cache
def _decoy_hash() -> str:
    """Checked against when the username is unknown, so that path costs one
    hash too. Made on first use, not at import, since every process imports
    this module and most never sign anyone in."""
    return hash_password(secrets.token_urlsafe(16))


def token_sha256(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def new_token() -> str:
    """A random 256-bit token, URL-safe."""
    return secrets.token_urlsafe(32)


def clean_username(username: str) -> str:
    name = (username or "").strip()
    if not name:
        raise AccountError("Choose a username.")
    if len(name) > USERNAME_MAX:
        raise AccountError(f"A username can be at most {USERNAME_MAX} characters.")
    return name


def check_password_rules(password: str) -> None:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AccountError(f"A password needs at least {MIN_PASSWORD_LENGTH} characters.")


async def find_account(session: AsyncSession, username: str) -> UserAccount | None:
    return (await session.execute(
        select(UserAccount).where(func.lower(UserAccount.username) == username.strip().lower())
    )).scalar_one_or_none()


async def create_account(
    session: AsyncSession, *, username: str, password: str, role: str,
) -> UserAccount:
    """A new account. Raises AccountError for a taken name, a short password
    or an unknown role. Flushes; the caller commits."""
    name = clean_username(username)
    check_password_rules(password)
    if role not in ROLES:
        raise AccountError(f"Unknown role {role!r}.")
    if await find_account(session, name) is not None:
        raise AccountError("That username is taken.")
    account = UserAccount(username=name, password_hash=hash_password(password), role=role)
    session.add(account)
    await session.flush()
    return account


# What an account owns, made before any account existed (an install upgraded
# from before sign-in). The first account takes it.
_OWNED = (Collection, SavedSearch)


async def adopt_unowned(session: AsyncSession, account: UserAccount) -> None:
    """Give the first account everything that has no owner yet. Flushes; the
    caller commits."""
    for model in _OWNED:
        await session.execute(
            update(model).where(model.user_id.is_(None)).values(user_id=account.id)
        )


async def authenticate(
    session: AsyncSession, username: str, password: str,
) -> UserAccount | None:
    """The account these credentials open, or None. A disabled account opens
    nothing."""
    account = await find_account(session, username or "")
    if account is None:
        verify_password(password or "", _decoy_hash())
        return None
    if not verify_password(password or "", account.password_hash) or account.disabled:
        return None
    return account


async def start_session(session: AsyncSession, account: UserAccount, *, days: int) -> str:
    """Sign `account` in: store a session and return the token for the cookie."""
    token = new_token()
    now = datetime.now(UTC)
    # Expired sessions are cleared here, where new ones are made, so the table
    # holds only live sign-ins without a sweep of its own.
    await session.execute(delete(UserSession).where(UserSession.expires_at <= now))
    session.add(UserSession(
        token_sha256=token_sha256(token), user_id=account.id,
        created_at=now, last_seen_at=now, expires_at=now + timedelta(days=days),
    ))
    account.last_signed_in_at = now
    await session.flush()
    return token


async def resolve_session(
    session: AsyncSession, token: str | None, *, days: int,
) -> SignedIn | None:
    """The account a cookie's token belongs to, or None when the token is
    unknown, expired, or its account is disabled. Extends the session's life
    when it was last used over an hour ago."""
    if not token:
        return None
    try:
        digest = token_sha256(token)
    except UnicodeEncodeError:
        return None
    row = (await session.execute(
        select(UserSession, UserAccount)
        .join(UserAccount, UserAccount.id == UserSession.user_id)
        .where(UserSession.token_sha256 == digest)
    )).one_or_none()
    if row is None:
        return None
    sess, account = row
    now = datetime.now(UTC)
    if sess.expires_at <= now or account.disabled:
        return None
    if now - sess.last_seen_at >= _TOUCH_EVERY:
        sess.last_seen_at = now
        sess.expires_at = now + timedelta(days=days)
        await session.commit()
    return SignedIn(account.id, account.username, account.role, account.can_tag)


async def end_session(session: AsyncSession, token: str | None) -> None:
    if not token:
        return
    try:
        digest = token_sha256(token)
    except UnicodeEncodeError:
        return
    await session.execute(delete(UserSession).where(UserSession.token_sha256 == digest))


# --- people -------------------------------------------------------------------


async def end_sessions(
    session: AsyncSession, user_id: int, *, keep_token: str | None = None,
) -> None:
    """Sign `user_id` out everywhere, except the session `keep_token` opens."""
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token:
        stmt = stmt.where(UserSession.token_sha256 != token_sha256(keep_token))
    await session.execute(stmt)


async def set_password(
    session: AsyncSession, account: UserAccount, password: str,
    *, keep_token: str | None = None,
) -> None:
    """Give `account` a new password and end its other sessions. Raises
    AccountError for a password that breaks the rules."""
    check_password_rules(password)
    account.password_hash = hash_password(password)
    await end_sessions(session, account.id, keep_token=keep_token)
    await session.flush()


async def change_account(
    session: AsyncSession, account: UserAccount, *, by: int,
    role: str | None = None, can_tag: bool | None | object = ...,
    disabled: bool | None = None,
) -> None:
    """Change an account's role, tagging switch (`None` lets the role decide)
    or disabled flag. Raises AccountError when the change would leave no admin
    who can sign in, or when `by` would disable their own account."""
    if role is not None and role not in ROLES:
        raise AccountError(f"Unknown role {role!r}.")
    if disabled and account.id == by:
        raise AccountError("You can't disable your own account.")
    stays_admin = (role or account.role) == "admin" and not (
        account.disabled if disabled is None else disabled
    )
    if account.role == "admin" and not account.disabled and not stays_admin:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:k)"), {"k": _ADMIN_CHANGE_LOCK},
        )
        others = (await session.execute(
            select(func.count(UserAccount.id)).where(
                UserAccount.role == "admin", UserAccount.disabled.is_(False),
                UserAccount.id != account.id,
            )
        )).scalar_one()
        if not others:
            raise AccountError(
                f"{account.username} is the only admin. Make another account an "
                "admin first."
            )
    if role is not None:
        account.role = role
    if can_tag is not ...:
        account.can_tag = can_tag
    if disabled is not None:
        account.disabled = disabled
        if disabled:
            await end_sessions(session, account.id)
    await session.flush()


# --- invites ------------------------------------------------------------------


async def create_invite(
    session: AsyncSession, *, role: str, days: int, by: int,
) -> tuple[UserInvite, str]:
    """A new invite and its token, which is never readable again."""
    if role not in ROLES:
        raise AccountError(f"Unknown role {role!r}.")
    if days not in INVITE_DAYS:
        raise AccountError(f"An invite lasts {', '.join(map(str, INVITE_DAYS))} days.")
    token = new_token()
    invite = UserInvite(
        token_sha256=token_sha256(token), role=role, created_by=by,
        expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    session.add(invite)
    await session.flush()
    return invite, token


async def open_invite(session: AsyncSession, token: str | None) -> UserInvite | None:
    """The unspent, unexpired invite `token` opens, or None."""
    if not token:
        return None
    try:
        digest = token_sha256(token)
    except UnicodeEncodeError:
        return None
    return (await session.execute(
        select(UserInvite).where(
            UserInvite.token_sha256 == digest, UserInvite.used_at.is_(None),
            UserInvite.expires_at > datetime.now(UTC),
        )
    )).scalar_one_or_none()


async def join_with_invite(
    session: AsyncSession, token: str | None, *, username: str, password: str,
) -> UserAccount:
    """Make the account an invite is for and spend the invite. Raises
    AccountError when the invite is unknown, used or expired, or the
    username or password is refused. Flushes; the caller commits."""
    invite = await open_invite(session, token)
    if invite is None:
        raise AccountError("This invite has been used or has expired. Ask for a new one.")
    account = await create_account(
        session, username=username, password=password, role=invite.role,
    )
    spent = await session.execute(
        update(UserInvite)
        .where(UserInvite.id == invite.id, UserInvite.used_at.is_(None))
        .values(used_at=datetime.now(UTC), used_by=account.id)
    )
    if spent.rowcount != 1:
        raise AccountError("This invite has just been used. Ask for a new one.")
    # The groups the invite named; one deleted since is gone from it already.
    await session.execute(
        insert(account_group_member).from_select(
            ["group_id", "user_id"],
            select(user_invite_group.c.group_id, literal(account.id))
            .where(user_invite_group.c.invite_id == invite.id),
        )
    )
    return account
