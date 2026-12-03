"""Alembic environment (async; PostgreSQL, and SQLite for revisions after the SQLite baseline).

`banyan migrate` and the tests pass `database_url` and `schema` through `config.attributes`; plain
`uv run alembic ...` falls back to `Settings`. The schema is created first in its own transaction;
tables land in it through `search_path` (set by the engine), and `alembic_version` is pinned to
it so a stray `public.alembic_version` is never picked up instead.
"""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection

from banyan.config import Settings
from banyan.models import Base
from banyan.storage.db import engine_scope, prepare_schema

config = context.config
target_metadata = Base.metadata


def _target() -> tuple[str, str]:
    url = config.attributes.get("database_url")
    schema = config.attributes.get("schema")
    if url is None or schema is None:
        settings = Settings()
        url = url or settings.database_url
        schema = schema or settings.db_schema
    return url, schema


def _not_the_version_table(name: str | None, type_: str, parent_names: object) -> bool:
    # Autogenerate sees alembic_version in our schema as an unknown table and would drop it.
    return not (type_ == "table" and name == "alembic_version")


def _run(connection: Connection, schema: str) -> None:
    sqlite = connection.dialect.name == "sqlite"
    if sqlite:
        # Batch mode copies a table and drops the old one. With foreign keys on (storage/db.py
        # turns them on for every connection) that DROP cascades: migrating `topics` deleted every
        # node, branch and message (2026-12-03). The pragma only takes effect outside a
        # transaction, so it goes first; the check after the revisions catches what they broke.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite has no schemas, and ALTER TABLE only through batch mode (copy and move).
        version_table_schema=None if sqlite else schema,
        render_as_batch=sqlite,
        include_name=_not_the_version_table,
    )
    with context.begin_transaction():
        context.run_migrations()
        if sqlite:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"rows with broken foreign keys after migrating: {broken[:5]}")


async def _run_online() -> None:
    url, schema = _target()
    async with engine_scope(url, schema=schema) as engine:
        await prepare_schema(engine, schema)
        async with engine.connect() as connection:
            await connection.run_sync(_run, schema)


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported; run against a database.")
asyncio.run(_run_online())
