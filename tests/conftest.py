"""Shared pytest fixtures.

The async db fixture provides an AsyncSession bound to a transaction that
gets rolled back after each test. CI provisions a real Postgres + pgvector
(see .forgejo/workflows/build.yml), so tests exercise the actual schema and
migration code paths.
"""

import base64
import contextlib
import hashlib
import os
import secrets

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, insert
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import sessionmaker

from backend.app import create_app
from backend.app.models import Base, UserAccount
from tests.doubles import InMemoryRedis


def _async_database_url() -> str:
    user = os.environ.get("DB_USER", "fabledcurator")
    password = os.environ["DB_PASSWORD"]
    host = os.environ.get("DB_HOST", "postgres")
    port = os.environ.get("DB_PORT", "5432")
    name = os.environ.get("DB_NAME", "fabledcurator_test")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{name}"


def _sync_database_url() -> str:
    user = os.environ.get("DB_USER", "fabledcurator")
    password = os.environ["DB_PASSWORD"]
    host = os.environ.get("DB_HOST", "postgres")
    port = os.environ.get("DB_PORT", "5432")
    name = os.environ.get("DB_NAME", "fabledcurator_test")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{name}"


@pytest_asyncio.fixture
async def engine():
    e = create_async_engine(_async_database_url(), future=True)
    yield e
    await e.dispose()


@pytest_asyncio.fixture
async def db(engine) -> AsyncSession:
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        await session.begin()
        try:
            yield session
        finally:
            await session.rollback()


@pytest.fixture
def sync_engine():
    e = create_engine(_sync_database_url(), future=True)
    yield e
    e.dispose()


@pytest.fixture
def db_sync(sync_engine):
    """Synchronous Session bound to a savepoint — used by Importer tests
    (the Importer is sync-only by design)."""
    SyncSession = sessionmaker(sync_engine, expire_on_commit=False)
    with SyncSession() as session:
        session.begin()
        try:
            yield session
        finally:
            session.rollback()


@pytest.fixture
def celery_conf():
    """Set Celery config keys for one test: `celery_conf(task_always_eager=True)`.
    The values they had before the test come back after it.

    Use this, not `monkeypatch.setattr(celery.conf, ...)`. Celery serves config
    keys through `__getattr__`, so monkeypatch sees no attribute to restore and
    deletes the key on undo instead; the delete raises, and every later undo of
    that test is skipped, leaking its patches into the tests after it.
    """
    from backend.app.celery_app import celery

    saved: dict[str, object] = {}

    def _set(**values: object) -> None:
        for key in values:
            saved.setdefault(key, celery.conf[key])
        celery.conf.update(values)

    yield _set
    celery.conf.update(saved)


@pytest_asyncio.fixture
async def app():
    return create_app()


_TEST_ADMIN_PASSWORD = "test-admin-password"


def _cheap_hash(password: str) -> str:
    """A hash in the app's own format, at the smallest scrypt cost. The stored
    hash names its cost, so checking it is instant; the app's real cost would
    add a tenth of a second to every test that signs in."""
    salt = secrets.token_bytes(8)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2, r=1, p=1, dklen=16)
    b64 = base64.b64encode
    return f"scrypt$2$1$1${b64(salt).decode()}${b64(digest).decode()}"


async def _sign_in_as(c, engine, role: str = "admin", can_tag: bool | None = None) -> None:
    """Make an account with `role` (and `can_tag`) and sign the test client
    `c` in as it, through the real sign-in route."""
    username = f"test-{role}-{secrets.token_hex(4)}"
    with engine.begin() as conn:
        conn.execute(insert(UserAccount).values(
            username=username, role=role, can_tag=can_tag,
            password_hash=_cheap_hash(_TEST_ADMIN_PASSWORD),
        ))
    resp = await c.post(
        "/api/auth/login", json={"username": username, "password": _TEST_ADMIN_PASSWORD},
    )
    assert resp.status_code == 200, "the test client could not sign in"


@pytest.fixture
def _signin_redis(monkeypatch, _redis_markers):
    monkeypatch.setattr("backend.app.api.auth.app_redis", lambda: _redis_markers)


@pytest_asyncio.fixture
async def client(app, request, _truncate_engine, _signin_redis):
    """The app's test client. In an integration test it is signed in as an
    admin, through the real sign-in route, since every route but a few
    requires an account. `anon_client` is the one for testing what a visitor
    who isn't signed in gets; `client_as` signs in with another role."""
    async with app.test_client() as c:
        if request.node.get_closest_marker("integration") is not None:
            await _sign_in_as(c, _truncate_engine)
        yield c


@pytest.fixture
def client_as(app, _truncate_engine, _signin_redis):
    """`async with client_as("viewer") as c:` a test client signed in as a
    new account with that role (and `can_tag=` if given)."""
    @contextlib.asynccontextmanager
    async def make(role: str, can_tag: bool | None = None):
        async with app.test_client() as c:
            await _sign_in_as(c, _truncate_engine, role, can_tag)
            yield c

    return make


@pytest_asyncio.fixture
async def anon_client(app):
    async with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def _fresh_gate_caches():
    """The sign-in gate keeps sessions and settings in memory for a few
    seconds; a test starts with none from the one before."""
    from backend.app import gate

    gate.clear_caches()
    yield
    gate.clear_caches()


# Migration-seeded baseline (singleton config like import_settings /
# ml_settings), captured lazily at the FIRST integration test's setup —
# when the CI integration job has just run `alembic upgrade head` so the DB
# is pristine. Cached module-wide. Never populated in the DB-less unit job
# because only integration-marked tests trigger the connection.
_SEED_SNAPSHOT: dict[str, list[dict]] | None = None


@pytest.fixture(scope="session")
def _truncate_engine():
    """Session-scoped sync engine reused by the per-test DB-reset teardown.

    Creating a fresh engine + Postgres connection for EVERY test's teardown was
    the integration suite's dominant cost — `--durations` showed the 15 slowest
    operations in both long shards were all ~1.5-2s teardowns, i.e. the
    connect+SCRAM handshake, not test logic. A single pooled connection reused
    across teardowns cuts that to the TRUNCATE itself. `pool_pre_ping` guards
    against Postgres reaping the idle connection mid-suite (a stale-connection
    failure would be a nasty flaky bounce; the ping is sub-millisecond).

    `create_engine` is lazy — it opens no connection until first `.begin()` —
    so the no-DB unit job instantiates this object but never connects.
    """
    eng = create_engine(_sync_database_url(), future=True, pool_pre_ping=True)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _redis_markers(monkeypatch):
    """The app keeps small markers in Redis: the cursors of the chunked
    re-extract and integrity-verify chains, and the import scan's lock. The
    integration lane has a real Redis and reuses ids after each truncate, so a
    marker left by one test would change what the next one does. Each test gets
    its own in-memory store. The locks all go through
    services.redis_client.single_flight, which looks the client up there."""
    fake = InMemoryRedis()
    monkeypatch.setattr("backend.app.tasks._chain.app_redis", lambda: fake)
    monkeypatch.setattr("backend.app.services.redis_client.app_redis", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _reset_db_after_integration(request, _truncate_engine):
    """Integration tests exercise app/celery code that commits on its own
    connection, which the rollback fixtures above can't undo — so data
    would leak between tests. Capture the seeded baseline at the first
    integration test, then after each integration-marked test truncate
    every model table and restore that baseline. Touches the DB ONLY for
    integration-marked tests, so the no-DB fast unit job is untouched.

    Uses the session-scoped `_truncate_engine` (pooled, reused) rather than
    building a fresh engine per test — see that fixture's docstring.
    """
    global _SEED_SNAPSHOT
    is_integration = request.node.get_closest_marker("integration") is not None

    if is_integration and _SEED_SNAPSHOT is None:
        snap: dict[str, list[dict]] = {}
        with _truncate_engine.connect() as conn:
            for t in Base.metadata.sorted_tables:
                rows = [
                    dict(m)
                    for m in conn.execute(t.select()).mappings().all()
                ]
                if rows:
                    snap[t.name] = rows
        _SEED_SNAPSHOT = snap

    yield

    if not is_integration:
        return
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    if not tables:
        return
    with _truncate_engine.begin() as conn:
        conn.exec_driver_sql(
            f"TRUNCATE {tables} RESTART IDENTITY CASCADE"
        )
        for t in Base.metadata.sorted_tables:
            rows = (_SEED_SNAPSHOT or {}).get(t.name)
            if rows:
                conn.execute(t.insert(), rows)
                # Restored rows carry their explicit ids while RESTART
                # IDENTITY reset the sequence to 1, so the next ORM insert
                # would collide on the PK (bitten by migration 0075's seeded
                # system tags: every Tag insert failed with pk_tag id=1).
                # Resync any serial id sequence past the restored rows.
                if "id" in t.c:
                    conn.exec_driver_sql(
                        f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                        f"(SELECT COALESCE(MAX(id), 1) FROM {t.name})) "
                        f"WHERE pg_get_serial_sequence('{t.name}', 'id') IS NOT NULL"
                    )


@pytest_asyncio.fixture(autouse=True)
async def _dispose_app_engine(request):
    """The app's shared async engine (extensions.get_engine) is a process
    singleton, but pytest-asyncio gives each test a fresh event loop;
    asyncpg connections are loop-bound, so reuse across tests raises
    'attached to a different loop'. Dispose after each integration test so
    the next test rebuilds the engine on its own loop.
    """
    yield
    if request.node.get_closest_marker("integration") is None:
        return
    from backend.app import extensions
    await extensions.dispose_engine()
