"""A SQLite database (client edition) is created with `create_all` + stamp head, and later releases
upgrade it with the revisions after the SQLite baseline."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from banyan.bootstrap import SQLITE_BASELINE, alembic_config, ensure_schema
from banyan.models import Base
from banyan.storage.db import engine_scope


def _head() -> str:
    head = ScriptDirectory.from_config(alembic_config("sqlite://", "banyan")).get_current_head()
    assert head is not None
    return head


async def _state(url: str) -> tuple[str | None, set[str]]:
    async with engine_scope(url, schema="banyan") as engine, engine.connect() as conn:
        tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
        version = await conn.scalar(text("SELECT version_num FROM alembic_version"))
        return version, tables


async def test_sqlite_bootstrap_is_idempotent(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path}/b.db"
    await asyncio.to_thread(ensure_schema, url, "banyan")
    await asyncio.to_thread(ensure_schema, url, "banyan")  # second run: upgrade, no create
    version, tables = await _state(url)
    assert version == _head()
    assert tables == set(Base.metadata.tables) | {"alembic_version"}


async def test_sqlite_revisions_after_the_baseline_run_both_ways(tmp_path: Path) -> None:
    # A new database is created at head; one made by an older release sits at a revision between
    # the baseline and head. Every revision after the baseline must therefore run on SQLite
    # (render_as_batch, data steps per dialect): down to the baseline and back up to head.
    url = f"sqlite+aiosqlite:///{tmp_path}/b.db"
    await asyncio.to_thread(ensure_schema, url, "banyan")
    config = alembic_config(url, "banyan")
    await asyncio.to_thread(command.downgrade, config, SQLITE_BASELINE)
    assert (await _state(url))[0] == SQLITE_BASELINE
    await asyncio.to_thread(ensure_schema, url, "banyan")
    version, tables = await _state(url)
    assert version == _head()
    assert tables == set(Base.metadata.tables) | {"alembic_version"}
