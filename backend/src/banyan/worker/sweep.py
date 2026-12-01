"""Answers left `streaming` by a process that died (design §9): without this their branch would
answer 409 forever. Run at startup and periodically by the worker."""

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.models import Message, MessageStatus
from banyan.models.base import utcnow

INTERRUPTED = {"step": "interrupted", "status": "failed", "detail": {"reason": "process_ended"}}


async def sweep_stale_streams(
    sessions: async_sessionmaker[AsyncSession], *, older_than_s: float
) -> int:
    cutoff = utcnow() - timedelta(seconds=older_than_s)
    swept = 0
    async with sessions() as s:
        stale = (
            await s.execute(
                select(Message.id, Message.path).where(
                    Message.status == MessageStatus.STREAMING, Message.updated_at < cutoff
                )
            )
        ).all()
        for message_id, path in stale:
            # The path is extended in Python (no JSONB `||`, so SQLite works too). Only while the
            # answer is still streaming and still stale: one that committed or sent a heartbeat
            # since the read is left alone.
            result = await s.execute(
                update(Message)
                .where(
                    Message.id == message_id,
                    Message.status == MessageStatus.STREAMING,
                    Message.updated_at < cutoff,
                )
                .values(status=MessageStatus.FAILED, path=[*path, INTERRUPTED])
            )
            swept += result.rowcount  # type: ignore[attr-defined]
        await s.commit()
    return swept
