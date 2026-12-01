"""The engine accepts PostgreSQL and SQLite (the client edition) and nothing else."""

from pathlib import Path

import pytest
from sqlalchemy import text

from banyan.storage.db import create_engine, engine_scope, is_sqlite, prepare_schema


async def test_sqlite_engine_sets_pragmas(tmp_path: Path) -> None:
    async with engine_scope(f"sqlite+aiosqlite:///{tmp_path}/b.db", schema="banyan") as engine:
        await prepare_schema(engine, "banyan")  # no schemas in SQLite: a no-op, not an error
        async with engine.connect() as conn:
            assert (await conn.scalar(text("PRAGMA journal_mode"))) == "wal"
            assert (await conn.scalar(text("PRAGMA busy_timeout"))) == 5000
            assert (await conn.scalar(text("PRAGMA foreign_keys"))) == 1


def test_other_backends_still_refused() -> None:
    with pytest.raises(ValueError, match="mysql"):
        create_engine("mysql+aiomysql://x/y", schema="banyan")


def test_is_sqlite() -> None:
    assert is_sqlite("sqlite+aiosqlite:///b.db")
    assert not is_sqlite("postgresql+asyncpg://u@h/db")
