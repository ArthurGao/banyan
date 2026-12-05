"""Step 7, record (design §6.2, §9): the commit point. The answer, its usage rows and its jobs are
written in one transaction; a failed or aborted answer keeps its usage rows and enqueues nothing.

Every final state is a compare-and-set on `status = 'streaming'`: whichever write comes first wins
and the other changes nothing, so an abort racing a commit cannot half-apply either.
"""

import uuid
from typing import Any

from sqlalchemy import delete, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.llm import UsageCollector
from banyan.models import (
    ErrorKind,
    JobKind,
    Message,
    MessageStatus,
    UsageLog,
    enqueue,
)
from banyan.pipeline.events import PathEntry
from banyan.pipeline.types import AskInput, AskResult


async def done(
    sessions: async_sessionmaker[AsyncSession], inp: AskInput, result: AskResult,
    usage: UsageCollector, path: list[PathEntry],
) -> bool:  # fmt: skip
    """True when this call committed the answer."""
    async with sessions() as s:
        committed = await _finish(
            s, inp.message_id, MessageStatus.DONE, path,
            content_md=result.answer.content, source=result.answer.source,
            provenance=",".join(result.answer.roles),
            steward_retrieval_ids=result.retrieval_ids, cited_entry_ids=result.cited_entry_ids,
            citations=[
                c.model_dump(mode="json", exclude_none=True) for c in result.answer.citations
            ],
            valid_to=result.answer.valid_to,
        )  # fmt: skip
        if not committed:
            return False
        add_usage(s, usage)
        for job in result.jobs:
            await enqueue(
                s,
                JobKind(job.kind),
                key=job.idempotency_key,
                payload=job.payload,
                dedupe_key=job.dedupe_key,
            )
        if inp.supersedes is not None:
            # In the same commit as the new answer: the old one is replaced only if this lands.
            await s.execute(
                update(Message)
                .where(Message.id == inp.supersedes)
                .values(superseded_by=inp.message_id)
            )
        await s.commit()
        return True


async def ended(
    sessions: async_sessionmaker[AsyncSession],
    message_id: uuid.UUID,
    status: MessageStatus,
    usage: UsageCollector,
    path: list[PathEntry],
) -> None:
    """A failed or aborted answer: status, path and usage, never jobs (design §9)."""
    async with sessions() as s:
        if await _finish(s, message_id, status, path):
            add_usage(s, usage)
            await s.commit()


async def discarded(
    sessions: async_sessionmaker[AsyncSession], message_id: uuid.UUID, usage: UsageCollector
) -> None:
    """A background answer whose model was out of reach (design §7.1): its placeholder goes, so a
    paused job leaves no trace; the attempts' usage stays (§7.2), no longer tied to a message."""
    async with sessions() as s:
        result = await s.execute(
            delete(Message).where(
                Message.id == message_id, Message.status == MessageStatus.STREAMING
            )
        )
        assert isinstance(result, CursorResult)
        if result.rowcount == 1:
            add_usage(s, usage, detached=True)
            await s.commit()


async def _finish(
    s: AsyncSession, message_id: uuid.UUID, status: MessageStatus, path: list[PathEntry],
    **values: Any,
) -> bool:  # fmt: skip
    result = await s.execute(
        update(Message)
        .where(Message.id == message_id, Message.status == MessageStatus.STREAMING)
        .values(status=status, path=[p.model_dump() for p in path], **values)
    )
    assert isinstance(result, CursorResult)
    return result.rowcount == 1


def add_usage(s: AsyncSession, usage: UsageCollector, *, detached: bool = False) -> None:
    """One row per attempt (design §4), in the caller's transaction; `detached`: without the
    message (it was discarded)."""
    for r in usage.records:
        s.add(
            UsageLog(
                topic_id=r.context.topic_id,
                message_id=None if detached else r.context.message_id,
                role=r.role,
                provider=r.provider,
                model=r.model,
                attempt=r.attempt,
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                path_kind=r.context.path_kind,
                generation_run_id=r.context.generation_run_id,
                import_run_id=r.context.import_run_id,
                ok=r.ok,
                error_kind=ErrorKind(r.error_kind) if r.error_kind else None,
                latency_ms=r.latency_ms,
            )
        )


async def save_usage(sessions: async_sessionmaker[AsyncSession], usage: UsageCollector) -> None:
    """Usage of a call that is not part of an answer's commit (jobs, JSON requests), in its own
    transaction: written whatever happened after the provider answered."""
    async with sessions() as s:
        add_usage(s, usage)
        await s.commit()
