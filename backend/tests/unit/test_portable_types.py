"""Column types and partial indexes behave the same on SQLite as on PostgreSQL (client edition)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.dialects import sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.ids import uuid7
from banyan.models import Base
from banyan.models.enums import (
    BranchKind,
    JobKind,
    JobStatus,
    MessageRole,
    MessageStatus,
    RunStatus,
)
from banyan.models.tables import Branch, GenerationRun, Job, Message, Node, Topic
from banyan.models.types import UtcDateTime
from banyan.storage.db import engine_scope, session_factory
from tests.conftest import Sessions


@pytest.fixture
async def sessions(tmp_path: Path) -> AsyncIterator[Sessions]:
    async with engine_scope(f"sqlite+aiosqlite:///{tmp_path}/t.db", schema="banyan") as engine:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield session_factory(engine)


async def _node(s: AsyncSession) -> Node:
    topic = Topic(title="T")
    s.add(topic)
    await s.flush()
    node = Node(topic_id=topic.id, position=0, depth=0, title="N")
    s.add(node)
    await s.flush()
    return node


async def test_datetimes_come_back_aware_utc(sessions: Sessions) -> None:
    nz = timezone(timedelta(hours=13))
    async with sessions() as s:
        topic = Topic(title="T", created_at=datetime(2026, 12, 1, 10, 0, tzinfo=nz))
        s.add(topic)
        await s.commit()
        topic_id = topic.id
    async with sessions() as s:
        got = await s.get(Topic, topic_id)
        assert got is not None
        assert got.created_at == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
        assert got.created_at.utcoffset() == timedelta(0)


async def test_lists_round_trip(sessions: Sessions) -> None:
    run_nodes = [uuid7(), uuid7()]
    async with sessions() as s:
        node = await _node(s)
        branch = Branch(node_id=node.id, kind=BranchKind.QUESTION, title="Q")
        s.add(branch)
        await s.flush()
        msg = Message(
            branch_id=branch.id,
            role=MessageRole.ASSISTANT,
            status=MessageStatus.DONE,
            cited_entry_ids=["a", "b"],
            path=[{"step": "retrieve"}],
        )
        run = GenerationRun(
            topic_id=node.topic_id, node_ids=run_nodes, token_budget=10, estimate={"x": 1}
        )
        s.add_all([msg, run])
        await s.commit()
        ids = (msg.id, run.id)
    async with sessions() as s:
        got_msg = await s.get(Message, ids[0])
        got_run = await s.get(GenerationRun, ids[1])
        assert got_msg is not None and got_run is not None
        assert got_msg.cited_entry_ids == ["a", "b"]
        assert got_msg.proposed_entry_ids == []
        assert got_msg.path == [{"step": "retrieve"}]
        assert got_run.node_ids == run_nodes
        assert all(isinstance(n, uuid.UUID) for n in got_run.node_ids)


async def _commits(sessions: Sessions, *rows: object) -> bool:
    async with sessions() as s:
        s.add_all(rows)
        try:
            await s.commit()
        except IntegrityError:
            return False
    return True


async def test_one_main_branch_per_node(sessions: Sessions) -> None:
    async with sessions() as s:
        node = await _node(s)
        await s.commit()
    main = BranchKind.MAIN
    assert await _commits(sessions, Branch(node_id=node.id, kind=main, title="a"))
    assert not await _commits(sessions, Branch(node_id=node.id, kind=main, title="b"))
    q = BranchKind.QUESTION
    assert await _commits(
        sessions,
        Branch(node_id=node.id, kind=q, title="c"),
        Branch(node_id=node.id, kind=q, title="d"),
    )


async def test_one_streaming_message_per_branch(sessions: Sessions) -> None:
    async with sessions() as s:
        node = await _node(s)
        branch = Branch(node_id=node.id, kind=BranchKind.QUESTION, title="Q")
        s.add(branch)
        await s.commit()

    def msg(status: MessageStatus) -> Message:
        return Message(branch_id=branch.id, role=MessageRole.ASSISTANT, status=status)

    assert await _commits(sessions, msg(MessageStatus.STREAMING), msg(MessageStatus.DONE))
    assert not await _commits(sessions, msg(MessageStatus.STREAMING))
    assert await _commits(sessions, msg(MessageStatus.DONE))


async def test_one_active_run_per_topic(sessions: Sessions) -> None:
    async with sessions() as s:
        node = await _node(s)
        await s.commit()

    def run(status: RunStatus) -> GenerationRun:
        return GenerationRun(
            topic_id=node.topic_id, status=status, node_ids=[], token_budget=1, estimate={}
        )

    assert await _commits(sessions, run(RunStatus.PAUSED), run(RunStatus.DONE))
    assert not await _commits(sessions, run(RunStatus.RUNNING))
    assert not await _commits(sessions, run(RunStatus.BUDGET_EXHAUSTED))
    assert await _commits(sessions, run(RunStatus.CANCELLED))


async def test_one_pending_job_per_dedupe_key(sessions: Sessions) -> None:
    def job(key: str, status: JobStatus, dedupe: str | None = "k") -> Job:
        return Job(kind=JobKind.NOTES_UPDATE, idempotency_key=key, status=status, dedupe_key=dedupe)

    assert await _commits(sessions, job("1", JobStatus.PENDING), job("2", JobStatus.DONE))
    assert not await _commits(sessions, job("3", JobStatus.PENDING))
    assert await _commits(
        sessions, job("4", JobStatus.PENDING, None), job("5", JobStatus.PENDING, None)
    )


def test_naive_datetime_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        UtcDateTime().process_bind_param(datetime(2026, 1, 1), sqlite.dialect())
