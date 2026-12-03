"""A SQLite database (client edition) is created with `create_all` + stamp head, and later releases
upgrade it with the revisions after the SQLite baseline."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from banyan.bootstrap import SQLITE_BASELINE, alembic_config, ensure_schema
from banyan.models import (
    Base,
    Branch,
    BranchKind,
    Message,
    MessageRole,
    MessageStatus,
    Node,
    NodeNotes,
    Topic,
)
from banyan.storage.db import engine_scope, session_factory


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


async def _rows(url: str) -> dict[str, int]:
    tables = ["topics", "nodes", "branches", "messages", "node_notes"]
    async with engine_scope(url, schema="banyan") as engine, engine.connect() as conn:
        return {t: await conn.scalar(text(f"SELECT count(*) FROM {t}")) or 0 for t in tables}


async def test_sqlite_revisions_keep_the_learners_rows(tmp_path: Path) -> None:
    # A batch revision copies a table and drops the old one; with foreign keys on, dropping
    # `topics` or `nodes` cascaded to everything under them (2026-12-03: a client lost its
    # outlines, branches and messages on upgrading to 0012). Rows must survive both ways.
    url = f"sqlite+aiosqlite:///{tmp_path}/b.db"
    await asyncio.to_thread(ensure_schema, url, "banyan")
    async with engine_scope(url, schema="banyan") as engine:
        async with session_factory(engine)() as s:
            topic = Topic(title="Calculus")
            s.add(topic)
            await s.flush()
            node = Node(topic_id=topic.id, position=0, depth=0, title="Limits")
            s.add(node)
            await s.flush()
            branch = Branch(node_id=node.id, kind=BranchKind.MAIN, title="Limits")
            s.add_all([branch, NodeNotes(node_id=node.id, content="notes", version=1)])
            await s.flush()
            done = MessageStatus.DONE
            s.add(Message(branch_id=branch.id, role=MessageRole.ASSISTANT, status=done))
            await s.commit()
    before = await _rows(url)
    assert before == {"topics": 1, "nodes": 1, "branches": 1, "messages": 1, "node_notes": 1}

    config = alembic_config(url, "banyan")
    await asyncio.to_thread(command.downgrade, config, SQLITE_BASELINE)
    assert await _rows(url) == before
    await asyncio.to_thread(command.upgrade, config, "head")
    assert await _rows(url) == before
