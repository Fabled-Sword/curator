"""Hold a worker lane until the database schema matches this image.

    python -m backend.app.scripts.wait_for_schema [--timeout SECONDS]

The web role runs `alembic upgrade head` before it serves. The worker lanes
and the scheduler start at the same moment, beside it under supervisord or as
their own services. Without this wait, a lane on a fresh install reads tables
that don't exist yet and logs errors that make a working install look broken
(the scheduler's "could not read task_run", maintenance_long's "resuming
off-site runs failed"). On an upgrade, it runs new code against the old schema
until the migration ends.

Ready means the database is at this image's head revision, or at a revision
this image doesn't know: a newer image migrated it, and rolling back to an
older image must not hold its lanes forever. After the timeout the lane starts
anyway, with a warning, because a lane that never starts is worse than one
that logs errors.

While it waits it holds the migration marker the healthcheck reads (unless
another live process already holds it), so a migration slower than the
healthcheck's start period doesn't get the container killed.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..config import get_config
from .healthcheck import MIGRATING_FILE, migrating

# Long enough for a migration over a large library, which takes minutes, not
# hours. A lane still waiting after this starts anyway.
DEFAULT_TIMEOUT = 600.0
POLL_SECONDS = 2.0
# Progress every N polls. `docker logs` on a waiting lane must say what it is
# waiting for, or it reads as a hang.
REPORT_EVERY = 15


def schema_ready(db_revision: str | None, script: ScriptDirectory) -> bool:
    """True once the database needs nothing from this image's migrations."""
    if db_revision is None:
        return False
    if db_revision == script.get_current_head():
        return True
    try:
        script.get_revision(db_revision)
    except CommandError:
        return True
    return False


def current_revision(engine) -> str | None:
    """The database's alembic revision, or None while there is none yet (a
    fresh database before the first migration creates alembic_version)."""
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except SQLAlchemyError:
        return None


def hold_marker(path: str = MIGRATING_FILE) -> bool:
    """Write this process's pid to the migration marker, unless a live process
    (web's migration) already holds it. Returns whether this process holds it."""
    if migrating():
        return False
    try:
        with open(path, "w") as fh:
            fh.write(f"{os.getpid()}\n")
    except OSError:
        return False
    return True


def release_marker(path: str = MIGRATING_FILE) -> None:
    """Remove the marker if this process still holds it."""
    try:
        with open(path) as fh:
            if fh.read().strip() != str(os.getpid()):
                return
        os.remove(path)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Wait for the database schema.")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    ap.add_argument("--config", default="alembic.ini")
    args = ap.parse_args(argv)

    script = ScriptDirectory.from_config(Config(args.config))
    engine = create_engine(get_config().database_url_sync, pool_pre_ping=True)
    held = hold_marker()
    deadline = time.monotonic() + args.timeout
    polls = 0
    try:
        while True:
            rev = current_revision(engine)
            if schema_ready(rev, script):
                print(f"[wait] database schema is at {rev}")
                return 0
            if time.monotonic() >= deadline:
                print(
                    f"[wait] TIMEOUT: database schema still at {rev}, this image "
                    f"needs {script.get_current_head()}; starting anyway",
                    file=sys.stderr,
                )
                return 0
            polls += 1
            if polls % REPORT_EVERY == 0:
                print(
                    f"[wait] database schema at {rev}, waiting for "
                    f"{script.get_current_head()} (web runs the migration)"
                )
            time.sleep(POLL_SECONDS)
    finally:
        if held:
            release_marker()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
