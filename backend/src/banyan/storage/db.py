"""Async engine: PostgreSQL (server edition) or SQLite (client edition). On PostgreSQL Banyan's
tables live in one schema (default `banyan`) and extensions stay in public; SQLite has no schemas,
so the whole file is Banyan's."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.schema import CreateSchema

# Fail fast when the database is unreachable instead of hanging a health check.
CONNECT_TIMEOUT_SECONDS = 5
# SQLite has one writer at a time: a writer waits this long for the lock instead of failing at once.
SQLITE_BUSY_TIMEOUT_MS = 5000


def is_sqlite(database_url: str | URL) -> bool:
    return make_url(database_url).get_backend_name() == "sqlite"


def create_engine(
    database_url: str | URL, *, schema: str, connect_timeout_s: float = CONNECT_TIMEOUT_SECONDS
) -> AsyncEngine:
    url = make_url(database_url)
    backend = url.get_backend_name()
    if backend == "sqlite":
        return _sqlite_engine(url, connect_timeout_s)
    if backend != "postgresql":
        raise ValueError(f"Banyan needs PostgreSQL or SQLite, got {backend!r}")
    return create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={
            "timeout": connect_timeout_s,
            "server_settings": {"search_path": f"{schema}, public"},
        },
    )


def _sqlite_engine(url: URL, connect_timeout_s: float) -> AsyncEngine:
    engine = create_async_engine(url, connect_args={"timeout": connect_timeout_s})

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn: Any, _record: object) -> None:
        # WAL lets readers go on while the worker or an answer writes; foreign keys are off by
        # default in SQLite and the schema relies on their ON DELETE rules.
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


@asynccontextmanager
async def engine_scope(database_url: str | URL, *, schema: str) -> AsyncIterator[AsyncEngine]:
    """A short-lived engine that is always disposed (CLI, migrations, tests)."""
    engine = create_engine(database_url, schema=schema)
    try:
        yield engine
    finally:
        await engine.dispose()


async def prepare_schema(engine: AsyncEngine, schema: str) -> None:
    if engine.dialect.name == "sqlite":
        return
    async with engine.begin() as conn:
        await conn.execute(CreateSchema(schema, if_not_exists=True))


def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Objects stay readable after commit, so services can return what they just wrote."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def ping(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
