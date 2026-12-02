"""Get back into Fabled Curator from a shell in the container, when no admin
can sign in: a forgotten password on the only admin account, or every admin
disabled or demoted.

    python -m backend.app.scripts.account list
    python -m backend.app.scripts.account reset-password <username>
    python -m backend.app.scripts.account reset-password <username> --admin

`reset-password` asks for the new password twice (or reads it from the
FC_NEW_PASSWORD environment variable), signs the account out everywhere and
lets it sign in again if it was disabled. `--admin` also makes it an admin.

Someone who can run commands in the container already controls the whole
install, so this asks for no other proof.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import delete, func, select

from ..models import UserAccount, UserSession
from ..services.auth import AccountError, check_password_rules, hash_password
from ..tasks._sync_engine import sync_session_factory


def _new_password() -> str:
    given = os.environ.get("FC_NEW_PASSWORD")
    if given:
        return given
    first = getpass.getpass("New password: ")
    if getpass.getpass("New password again: ") != first:
        raise SystemExit("The passwords differ.")
    return first


def _list() -> None:
    with sync_session_factory()() as session:
        rows = session.execute(
            select(UserAccount).order_by(UserAccount.created_at, UserAccount.id)
        ).scalars().all()
        if not rows:
            print("No accounts yet. Open Curator in a browser to make the first one.")
        for a in rows:
            state = "  (can't sign in)" if a.disabled else ""
            print(f"{a.username:<32} {a.role}{state}")


def _reset(username: str, *, admin: bool) -> None:
    password = _new_password()
    try:
        check_password_rules(password)
    except AccountError as exc:
        raise SystemExit(str(exc)) from None
    with sync_session_factory()() as session:
        account = session.execute(
            select(UserAccount).where(func.lower(UserAccount.username) == username.lower())
        ).scalar_one_or_none()
        if account is None:
            raise SystemExit(f"No account is named {username!r}. `list` shows them.")
        account.password_hash = hash_password(password)
        account.disabled = False
        if admin:
            account.role = "admin"
        session.execute(delete(UserSession).where(UserSession.user_id == account.id))
        session.commit()
        print(f"{account.username} can sign in with the new password, as {account.role}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.scripts.account")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list the accounts and their roles")
    reset = sub.add_parser("reset-password", help="set a new password and let it sign in")
    reset.add_argument("username")
    reset.add_argument("--admin", action="store_true", help="also make the account an admin")
    args = parser.parse_args(argv)
    if args.command == "list":
        _list()
    else:
        _reset(args.username, admin=args.admin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
