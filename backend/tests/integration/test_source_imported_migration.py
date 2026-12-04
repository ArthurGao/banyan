"""Revision 0013 lets a message's source be `imported` (an explanation taken from an imported
document); a downgrade refuses while such a message exists and keeps every other row."""

import asyncio

import pytest
from alembic import command
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from banyan.bootstrap import alembic_config, ensure_schema
from banyan.models import (
    Branch,
    BranchKind,
    Message,
    MessageRole,
    MessageStatus,
    Node,
    Source,
    Topic,
)
from banyan.storage.db import engine_scope, session_factory
from tests.conftest import TEST_SCHEMA


async def _counts(db_url: str) -> tuple[int, int, int, int]:
    async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
        async with session_factory(engine)() as s:
            return (
                await s.scalar(select(func.count(Topic.id))) or 0,
                await s.scalar(select(func.count(Node.id))) or 0,
                await s.scalar(select(func.count(Branch.id))) or 0,
                await s.scalar(select(func.count(Message.id))) or 0,
            )


async def _set_sources(db_url: str, source: Source) -> None:
    async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
        async with session_factory(engine)() as s:
            await s.execute(update(Message).values(source=source.value))
            await s.commit()


async def test_imported_source_survives_downgrade_and_upgrade(db_url: str) -> None:
    await asyncio.to_thread(ensure_schema, db_url, TEST_SCHEMA)
    async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
        async with session_factory(engine)() as s:
            topic = Topic(title="Handbook")
            s.add(topic)
            await s.flush()
            node = Node(topic_id=topic.id, position=0, depth=0, title="What it is")
            s.add(node)
            await s.flush()
            branch = Branch(node_id=node.id, kind=BranchKind.MAIN, title="What it is")
            s.add(branch)
            await s.flush()
            role, done = MessageRole.ASSISTANT, MessageStatus.DONE
            s.add(Message(branch_id=branch.id, role=role, status=done, source=Source.LLM))
            s.add(Message(branch_id=branch.id, role=role, status=done, source=Source.IMPORTED))
            await s.commit()
    assert await _counts(db_url) == (1, 1, 1, 2)

    config = alembic_config(db_url, TEST_SCHEMA)
    # An imported message does not fit 0012's constraint: the downgrade refuses before touching
    # the table (a failed SQLite batch would leave its temporary copy behind), nothing lost.
    with pytest.raises(RuntimeError, match="imported"):
        await asyncio.to_thread(command.downgrade, config, "0012")
    assert await _counts(db_url) == (1, 1, 1, 2)

    async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
        async with session_factory(engine)() as s:
            await s.execute(delete(Message).where(Message.source == Source.IMPORTED.value))
            await s.commit()
    await asyncio.to_thread(command.downgrade, config, "0012")
    assert await _counts(db_url) == (1, 1, 1, 1)
    with pytest.raises(IntegrityError):
        await _set_sources(db_url, Source.IMPORTED)

    await asyncio.to_thread(command.upgrade, config, "head")
    await _set_sources(db_url, Source.IMPORTED)
    assert await _counts(db_url) == (1, 1, 1, 1)
