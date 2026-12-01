"""Revision 0010 moves jobs parked at PostgreSQL's 'infinity' to the portable sentinel (PostgreSQL
only: a SQLite database starts after it)."""

import asyncio

from alembic import command
from sqlalchemy import select, text

from banyan.bootstrap import alembic_config, ensure_schema
from banyan.jobs.queue import PARKED, JobQueue
from banyan.models import Job, JobKind
from banyan.storage.db import engine_scope, is_sqlite, session_factory
from tests.conftest import TEST_SCHEMA


async def test_infinity_jobs_stay_parked_after_0010(db_url: str) -> None:
    config = alembic_config(db_url, TEST_SCHEMA)
    if is_sqlite(db_url):
        # No 'infinity' in SQLite and no revision before 0010 runs there: 0010 must leave a
        # parked job alone. Re-run it on a database stamped just below it.
        await asyncio.to_thread(ensure_schema, db_url, TEST_SCHEMA)
        async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
            sessions = session_factory(engine)
            async with sessions() as s:
                kind = JobKind.COLLECTION_ENSURE
                s.add(Job(kind=kind, idempotency_key="parked", run_after=PARKED))
                await s.commit()
            await asyncio.to_thread(command.stamp, config, "0009")
            await asyncio.to_thread(command.upgrade, config, "0010")
            async with sessions() as s:
                parked = await s.scalar(select(Job.run_after))
        assert parked == PARKED
        return
    await asyncio.to_thread(command.upgrade, config, "0009")
    async with engine_scope(db_url, schema=TEST_SCHEMA) as engine:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO jobs (id, kind, payload, idempotency_key, status, attempts,"
                    " run_after, created_at, updated_at) VALUES (gen_random_uuid(),"
                    " 'collection_ensure', '{}', 'parked', 'pending', 0, 'infinity', now(), now())"
                )
            )
        await asyncio.to_thread(command.upgrade, config, "0010")
        sessions = session_factory(engine)
        async with sessions() as s:
            parked = await s.scalar(
                text("SELECT run_after FROM jobs WHERE idempotency_key = 'parked'")
            )
        assert parked == PARKED
        q = JobQueue(sessions, Job.__table__, worker_id="w", lease_s=1, max_attempts=3)  # type: ignore[arg-type]
        assert await q.next_due_s([JobKind.COLLECTION_ENSURE.value]) is None
