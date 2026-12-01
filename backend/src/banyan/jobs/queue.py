"""Claim, heartbeat, complete and fail jobs in one table.

The table needs: id, kind, payload, idempotency_key, status (pending|running|done|failed|dead),
attempts, run_after, last_error, locked_at, locked_by, created_at, updated_at.
"""

import asyncio
import uuid
import weakref
from collections.abc import Collection, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Table, and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.storage.clock import utcnow as now

MAX_ERROR_CHARS = 2000
CAP_LOCK = "banyan.jobs.cap"
# A paused or over-budget run parks its jobs here (design §4). A fixed far-future time instead of
# PostgreSQL's 'infinity', so the same value works on SQLite.
PARKED = datetime(9999, 12, 31, tzinfo=UTC)
# SQLite (client edition, one process): the in-process stand-in for the advisory lock, one per
# session factory so it never outlives the event loop that uses it.
_SQLITE_CAP_LOCKS: weakref.WeakKeyDictionary[object, asyncio.Lock] = weakref.WeakKeyDictionary()


class Permanent(Exception):
    """A failure no retry can fix (e.g. steward's 4xx, which it replays under the same key for
    24 hours, design §4): the job goes `dead` at once."""


class RetryLater(Exception):
    """Not a failure: the job cannot run yet (e.g. the node is busy). Back to `pending` after
    `after_s`, without spending an attempt."""

    def __init__(self, reason: str, *, after_s: float) -> None:
        super().__init__(reason)
        self.after_s = after_s


@dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    idempotency_key: str
    attempts: int  # including this one
    created_at: datetime
    token: str  # this claim's lease holder: updates by an earlier claim of the job match nothing


class JobQueue:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        table: Table,
        *,
        worker_id: str,
        lease_s: float,
        max_attempts: int,
        retry_window_s: float = 24 * 3600,
        base_backoff_s: float = 5.0,
        max_backoff_s: float = 3600.0,
    ) -> None:
        self._sessions = sessions
        self._t = table
        self.worker_id = worker_id
        self.lease = timedelta(seconds=lease_s)
        self.max_attempts = max_attempts
        # Every retry ends within this window of the job's creation: steward keeps an
        # Idempotency-Key for 24 hours (design §4).
        self.retry_window = timedelta(seconds=retry_window_s)
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        # The lock for caps depends on the dialect, so the factory must be bound to an engine.
        self._sqlite = sessions.kw["bind"].dialect.name == "sqlite"

    def _sqlite_cap_lock(self) -> asyncio.Lock:
        lock = _SQLITE_CAP_LOCKS.get(self._sessions)
        if lock is None:
            lock = _SQLITE_CAP_LOCKS[self._sessions] = asyncio.Lock()
        return lock

    async def next_due_s(self, kinds: Collection[str]) -> float | None:
        """Seconds until a job of `kinds` can be claimed (0 when one already can): the earliest
        pending `run_after`, or when a running job's lease expires. None when nothing waits,
        parked jobs (`run_after = PARKED`) included."""
        t = self._t
        of_kinds = t.c.kind.in_(sorted(kinds))
        pending = (
            select(func.min(t.c.run_after))
            .where(of_kinds, t.c.status == "pending", t.c.run_after < PARKED)
            .scalar_subquery()
        )
        leased = (
            select(func.min(t.c.locked_at))
            .where(of_kinds, t.c.status == "running")
            .scalar_subquery()
        )
        async with self._sessions() as s:
            row = (await s.execute(select(pending, leased))).one()
        pending_at: datetime | None = row[0]
        leased_at: datetime | None = row[1]
        due: list[datetime] = [pending_at] if pending_at is not None else []
        if leased_at is not None:
            due.append(leased_at + self.lease)
        if not due:
            return None
        return max((min(due) - now()).total_seconds(), 0.0)

    async def claim(
        self, kinds: Collection[str], caps: Mapping[str, int] | None = None
    ) -> Claimed | None:
        """The next due job of `kinds`, or a running one whose lease expired. Not claimed: a kind
        already running `caps[kind]` jobs, and a job whose dedupe key has another job running
        (one at a time per key, e.g. one notes update per node)."""
        t = self._t
        at = now()
        live = t.c.locked_at >= at - self.lease
        other = t.alias("other")
        token = f"{self.worker_id}#{uuid.uuid4().hex[:12]}"
        async with AsyncExitStack() as stack:
            s = await stack.enter_async_context(self._sessions())
            if caps and set(kinds) & set(caps):
                # Counting and claiming happen under one lock, or two claims could both see room
                # under a cap and both take a job. Held until this transaction ends.
                if self._sqlite:
                    await stack.enter_async_context(self._sqlite_cap_lock())
                else:
                    await s.execute(select(func.pg_advisory_xact_lock(func.hashtext(CAP_LOCK))))
            allowed = set(kinds) - await self._at_cap(s, caps or {}, live)
            if not allowed:
                return None
            row = (
                await s.execute(
                    select(t)
                    .where(
                        t.c.kind.in_(sorted(allowed)),
                        or_(
                            and_(t.c.status == "pending", t.c.run_after <= at),
                            and_(t.c.status == "running", ~live),
                        ),
                        ~exists().where(
                            other.c.dedupe_key == t.c.dedupe_key,
                            other.c.id != t.c.id,
                            other.c.status == "running",
                            other.c.locked_at >= at - self.lease,
                        ),
                    )
                    .order_by(t.c.run_after, t.c.created_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).first()
            if row is None:
                return None
            # Compare-and-set on what was read: even if two claims ever read the same row, only
            # one update matches.
            taken = await s.execute(
                update(t)
                .where(t.c.id == row.id, t.c.status == row.status, t.c.attempts == row.attempts)
                .values(
                    status="running",
                    locked_at=at,
                    locked_by=token,
                    attempts=row.attempts + 1,
                    updated_at=at,
                )
            )
            await s.commit()
        if not getattr(taken, "rowcount", 0):
            return None
        return Claimed(
            row.id, row.kind, row.payload, row.idempotency_key, row.attempts + 1, row.created_at,
            token,
        )  # fmt: skip

    async def heartbeat(self, job: Claimed) -> bool:
        """Extends the lease; False when another worker took the job over (lease expired)."""
        at = now()
        return await self._update(job, locked_at=at, updated_at=at)

    async def complete(self, job: Claimed) -> bool:
        return await self._update(
            job, status="done", locked_at=None, locked_by=None, last_error=None, updated_at=now(),
        )  # fmt: skip

    async def retry_later(self, job: Claimed, exc: RetryLater) -> bool:
        at = now()
        return await self._update(
            job, status="pending", attempts=job.attempts - 1, locked_at=None, locked_by=None,
            run_after=at + timedelta(seconds=exc.after_s),
            last_error=str(exc)[:MAX_ERROR_CHARS], updated_at=at,
        )  # fmt: skip

    async def due_now(self, reason: str) -> int:
        """Pending jobs that wait after a `RetryLater(reason)` become due now (what they waited
        for has happened). Returns how many."""
        t = self._t
        at = now()
        async with self._sessions() as s:
            result = await s.execute(
                update(t)
                .where(t.c.status == "pending", t.c.last_error == reason, t.c.run_after > at)
                .values(run_after=at, updated_at=at)
            )
            await s.commit()
        return int(getattr(result, "rowcount", 0))

    async def fail(self, job: Claimed, exc: BaseException) -> str:
        """Back to `pending` with backoff, or `dead`: permanent, out of attempts, or a retry
        that would land outside the window. Returns the new status."""
        delay = timedelta(seconds=self.backoff_s(job.attempts))
        at = now()
        dead = (
            isinstance(exc, Permanent)
            or job.attempts >= self.max_attempts
            or at + delay > job.created_at + self.retry_window
        )
        status = "dead" if dead else "pending"
        await self._update(
            job, status=status, locked_at=None, locked_by=None, last_error=error_text(exc),
            run_after=at if dead else at + delay, updated_at=at,
        )  # fmt: skip
        return status

    def backoff_s(self, attempts: int) -> float:
        return float(min(self.base_backoff_s * 2 ** max(attempts - 1, 0), self.max_backoff_s))

    async def _update(self, job: Claimed, **values: Any) -> bool:
        """Only while this claim still holds the job: a reclaimed job is no longer ours, even for
        another slot of the same worker."""
        t = self._t
        async with self._sessions() as s:
            result = await s.execute(
                update(t)
                .where(t.c.id == job.id, t.c.locked_by == job.token, t.c.status == "running")
                .values(**values)
            )
            await s.commit()
        return bool(getattr(result, "rowcount", 0))

    async def _at_cap(self, s: AsyncSession, caps: Mapping[str, int], live: Any) -> set[str]:
        if not caps:
            return set()
        t = self._t
        running = await s.execute(
            select(t.c.kind, func.count())
            .where(t.c.kind.in_(list(caps)), t.c.status == "running", live)
            .group_by(t.c.kind)
        )
        return {kind for kind, n in running.all() if n >= caps[kind]}


def error_text(exc: BaseException) -> str:
    """How a failure is stored: type and message, bounded (no tracebacks, no secrets in URLs)."""
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
