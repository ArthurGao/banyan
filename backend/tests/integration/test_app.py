"""The app against the real test database: migrations and /health."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from banyan.bootstrap import SQLITE_BASELINE, alembic_config, ensure_schema
from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.steward import FakeSteward
from banyan.storage.db import engine_scope, is_sqlite
from tests.conftest import TEST_SCHEMA, app_client, settings_for


async def _version(url: str) -> str | None:
    schema = None if is_sqlite(url) else TEST_SCHEMA  # SQLite has no schemas
    async with engine_scope(url, schema=TEST_SCHEMA) as engine, engine.connect() as conn:
        exists = await conn.run_sync(
            lambda c: inspect(c).has_table("alembic_version", schema=schema)
        )
        if not exists:
            return None
        table = "alembic_version" if schema is None else f"{schema}.alembic_version"
        version: str | None = await conn.scalar(text(f"SELECT version_num FROM {table}"))
        return version


async def test_migrations_reach_head_match_the_models_and_downgrade(db_url: str) -> None:
    cfg = alembic_config(db_url, TEST_SCHEMA)
    head = ScriptDirectory.from_config(cfg).get_current_head()
    if is_sqlite(db_url):
        # The client edition starts at the SQLite baseline (banyan.bootstrap): the database is
        # created at head, matches the models, and can go back down to the baseline.
        await asyncio.to_thread(ensure_schema, db_url, TEST_SCHEMA)
        assert await _version(db_url) == head
        await asyncio.to_thread(command.check, cfg)
        await asyncio.to_thread(command.downgrade, cfg, SQLITE_BASELINE)
        assert await _version(db_url) == SQLITE_BASELINE
        return
    await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _version(db_url) == head
    # The migrations create exactly what the models declare (raises on any drift).
    await asyncio.to_thread(command.check, cfg)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    assert await _version(db_url) is None


@pytest.fixture
async def http(db_url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(
        create_app(
            settings_for(db_url),
            steward=FakeSteward(),
            llm=FakeLLM(roles=[Role.NODE_EXPLAIN]).client(),
        )
    ) as client:
        yield client


async def test_health_is_ok_on_the_real_database(http: httpx.AsyncClient) -> None:
    response = await http.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {
            "db": "ok",
            "steward": "ok",
            "search": "not_configured",
            "roles": {"node.explain": "ok"},
            "aicli": "not_configured",
        },
    }


async def test_health_is_down_with_503_when_the_database_is_unreachable() -> None:
    # Nothing listens on port 1: the connection is refused at once.
    app = create_app(
        settings_for("postgresql+asyncpg://u:secret-pw@127.0.0.1:1/x"), llm=FakeLLM().client()
    )
    async with app_client(app) as client:
        response = await client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "down"
    assert response.json()["checks"]["db"] == "error"
    assert "secret-pw" not in response.text and "127.0.0.1" not in response.text
