"""The job runtime (design §4) on the real test database: claiming, leases, retries, caps."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from banyan.jobs import Claimed, JobQueue, Permanent, RetryLater
from banyan.jobs.queue import PARKED
from banyan.jobs.runner import Activity, run_one, run_worker
from banyan.models import Job, JobKind, JobStatus
from tests.conftest import Sessions, rows

KIND = JobKind.COLLECTION_ENSURE.value


def queue(db: Sessions, worker: str = "w1", *, lease_s: float = 0.4, attempts: int = 3) -> JobQueue:
    return JobQueue(db, Job.__table__, worker_id=worker, lease_s=lease_s,  # type: ignore[arg-type]
                    max_attempts=attempts, base_backoff_s=10)  # fmt: skip


async def add(db: Sessions, key: str, kind: str = KIND, **values: object) -> uuid.UUID:
    async with db() as s:
        job = Job(kind=JobKind(kind), idempotency_key=key, payload={"k": key}, **values)
        s.add(job)
        await s.commit()
        return job.id


async def job(db: Sessions, job_id: uuid.UUID) -> Job:
    async with db() as s:
        found = await s.get(Job, job_id)
        assert found is not None
        return found


async def test_claim_takes_the_oldest_due_job_and_leases_it(db: Sessions) -> None:
    first = await add(db, "a")
    await add(db, "b")
    await add(db, "later", run_after=datetime.now(UTC) + timedelta(hours=1))
    claimed = await queue(db).claim([KIND])
    assert claimed is not None and (claimed.id, claimed.attempts) == (first, 1)
    row = await job(db, first)
    assert (row.status, row.attempts) == (JobStatus.RUNNING, 1)
    assert row.locked_by == claimed.token and claimed.token.startswith("w1#")


async def test_many_workers_never_claim_the_same_job(db: Sessions) -> None:
    for round_ in range(5):
        await add(db, f"only-{round_}")
        # A lease far longer than the round: a takeover after expiry (attempts=2) is correct and
        # happened on a slow CI runner with 0.4 s; this test is about concurrent claims only.
        got = await asyncio.gather(
            *(queue(db, f"w{i}", lease_s=60).claim([KIND]) for i in range(20))
        )
        assert len([c for c in got if c is not None]) == 1


async def test_an_expired_lease_is_taken_over_and_the_old_worker_loses_it(db: Sessions) -> None:
    job_id = await add(db, "a")
    a, b = queue(db, "w1"), queue(db, "w2")
    claimed = await a.claim([KIND])
    assert claimed is not None
    assert await b.claim([KIND]) is None  # lease still live
    await asyncio.sleep(0.5)  # w1 died: no heartbeat
    taken = await b.claim([KIND])
    assert taken is not None and (taken.id, taken.attempts) == (job_id, 2)
    assert await a.complete(claimed) is False  # w1's late completion changes nothing
    assert (await job(db, job_id)).locked_by == taken.token and taken.token.startswith("w2#")


async def test_a_heartbeat_keeps_a_long_handler_its_job(db: Sessions) -> None:
    await add(db, "slow")
    a, b = queue(db, "w1"), queue(db, "w2")
    claimed = await a.claim([KIND])
    assert claimed is not None
    stolen: list[Claimed | None] = []

    async def slow(_: Claimed) -> None:
        await asyncio.sleep(0.6)  # longer than the 0.4 s lease
        stolen.append(await b.claim([KIND]))

    assert await run_one(a, {KIND: slow}, claimed) == "done"
    assert stolen == [None]


async def test_a_failure_backs_off_then_dies_after_max_attempts(db: Sessions) -> None:
    job_id = await add(db, "a")
    q = queue(db, attempts=2)

    async def broken(_: Claimed) -> None:
        raise ConnectionError("steward down")

    claimed = await q.claim([KIND])
    assert claimed is not None
    assert await run_one(q, {KIND: broken}, claimed) == "pending"
    row = await job(db, job_id)
    assert row.last_error == "ConnectionError: steward down"
    assert row.run_after > datetime.now(UTC) + timedelta(seconds=5)  # backoff 10 s
    async with db() as s:  # due again
        await s.execute(update(Job).values(run_after=datetime.now(UTC)))
        await s.commit()
    claimed = await q.claim([KIND])
    assert claimed is not None and claimed.attempts == 2
    assert await run_one(q, {KIND: broken}, claimed) == "dead"


async def test_permanent_dies_at_once(db: Sessions) -> None:
    job_id = await add(db, "a")
    q = queue(db)

    async def rejected(_: Claimed) -> None:
        raise Permanent("steward said 403")

    claimed = await q.claim([KIND])
    assert claimed is not None
    assert await run_one(q, {KIND: rejected}, claimed) == "dead"
    assert (await job(db, job_id)).status == JobStatus.DEAD


async def test_no_retry_lands_beyond_the_24_hour_window(db: Sessions) -> None:
    job_id = await add(db, "a")
    async with db() as s:
        await s.execute(
            update(Job).values(
                created_at=datetime.now(UTC) - timedelta(hours=23, minutes=59, seconds=55)
            )
        )
        await s.commit()
    q = queue(db, attempts=6)
    claimed = await q.claim([KIND])
    assert claimed is not None
    assert await q.fail(claimed, ConnectionError("x")) == "dead"  # a 10 s backoff would pass 24 h
    assert (await job(db, job_id)).status == JobStatus.DEAD


async def test_retry_later_does_not_spend_an_attempt(db: Sessions) -> None:
    job_id = await add(db, "a")
    q = queue(db)

    async def busy(_: Claimed) -> None:
        raise RetryLater("node busy", after_s=30)

    claimed = await q.claim([KIND])
    assert claimed is not None
    assert await run_one(q, {KIND: busy}, claimed) == "pending"
    row = await job(db, job_id)
    assert (row.status, row.attempts) == (JobStatus.PENDING, 0)
    assert row.run_after > datetime.now(UTC) + timedelta(seconds=20)


async def test_a_capped_kind_runs_at_most_that_many_at_once(db: Sessions) -> None:
    explain = JobKind.NODE_EXPLAIN.value
    await add(db, "n1", explain)
    await add(db, "n2", explain)
    await add(db, "c1")
    q = queue(db)
    caps = {explain: 1}
    first = await q.claim([explain, KIND], caps)
    second = await q.claim([explain, KIND], caps)
    third = await q.claim([explain, KIND], caps)
    assert first is not None and second is not None
    assert [first.kind, second.kind] == [explain, KIND]
    assert third is None  # n2 waits for n1


async def test_a_cap_holds_when_claims_interleave_after_counting(
    db: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Forces the race the cap lock exists for: both claims count the running jobs (none), then the
    # first claims and commits while the second still waits; the second then picks the next job.
    # Without the lock both start a capped job.
    explain = JobKind.NODE_EXPLAIN.value
    await add(db, "n1", explain)
    await add(db, "n2", explain)
    count = JobQueue._at_cap
    waits = iter([0.1, 0.4])

    async def count_then_yield(self: JobQueue, *args: Any) -> set[str]:
        full = await count(self, *args)
        await asyncio.sleep(next(waits, 0))
        return full

    monkeypatch.setattr(JobQueue, "_at_cap", count_then_yield)
    got = await asyncio.gather(
        *(queue(db, f"w{i}", lease_s=60).claim([explain], {explain: 1}) for i in range(2))
    )
    assert len([c for c in got if c is not None]) == 1


async def test_a_parked_job_is_never_claimed(db: Sessions) -> None:
    await add(db, "parked", run_after=PARKED)
    assert await queue(db).claim([KIND]) is None
    assert await queue(db).next_due_s([KIND]) is None


async def test_kinds_without_a_handler_are_not_claimed(db: Sessions) -> None:
    await add(db, "p", JobKind.KB_PROPOSE.value)
    assert await queue(db).claim([KIND]) is None


async def test_one_pending_job_per_dedupe_key(db: Sessions) -> None:
    await add(db, "a", dedupe_key="notes:n1")
    with pytest.raises(IntegrityError):
        await add(db, "b", dedupe_key="notes:n1")


async def test_the_worker_loop_runs_jobs_until_stopped(db: Sessions) -> None:
    ids = [await add(db, f"j{i}") for i in range(3)]
    seen: list[str] = []

    async def handle(claimed: Claimed) -> None:
        seen.append(claimed.idempotency_key)

    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(queue(db), {KIND: handle}, slots=2, poll_s=0.05, stop=stop)
    )
    for _ in range(100):
        if len(seen) == 3:
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)
    assert sorted(seen) == ["j0", "j1", "j2"]
    assert {(await job(db, i)).status for i in ids} == {JobStatus.DONE}
    assert all(j.locked_by is None for j in await rows(db, Job))


async def test_one_job_runs_at_a_time_per_dedupe_key(db: Sessions) -> None:
    await add(db, "first", dedupe_key="notes:n1")
    q = queue(db)
    running = await q.claim([KIND])
    assert running is not None
    await add(db, "second", dedupe_key="notes:n1")  # allowed: the first is no longer pending
    assert await q.claim([KIND]) is None  # not while "first" holds a live lease
    await q.complete(running)
    later = await q.claim([KIND])
    assert later is not None and later.idempotency_key == "second"


async def test_a_cap_holds_under_concurrent_claims(db: Sessions) -> None:
    explain = JobKind.NODE_EXPLAIN.value
    for round_ in range(3):
        async with db() as s:  # a clean slate each round
            await s.execute(update(Job).values(status=JobStatus.DONE))
            await s.commit()
        for i in range(6):
            await add(db, f"n{round_}-{i}", explain)
        # A long lease: under load the claimers wait on the lock, and a lease that expired
        # meanwhile would rightly stop counting toward the cap.
        got = await asyncio.gather(
            *(queue(db, f"w{i}", lease_s=60).claim([explain], {explain: 2}) for i in range(10))
        )
        assert len([c for c in got if c is not None]) == 2


async def test_a_reclaimed_job_is_fenced_from_its_previous_holder(db: Sessions) -> None:
    job_id = await add(db, "a")
    q = queue(db, "same-process")  # every slot of one process shares the worker id
    first = await q.claim([KIND])
    assert first is not None
    await asyncio.sleep(0.5)  # the first holder stalled past its lease
    second = await q.claim([KIND])
    assert second is not None and second.attempts == 2
    assert await q.heartbeat(first) is False
    assert await q.complete(first) is False  # the stale holder cannot finish the new claim
    assert (await job(db, job_id)).status == JobStatus.RUNNING
    assert await q.complete(second) is True


async def test_a_handler_that_lost_its_lease_is_cancelled(db: Sessions) -> None:
    job_id = await add(db, "a")
    q = queue(db, lease_s=0.3)
    claimed = await q.claim([KIND])
    assert claimed is not None
    cancelled = asyncio.Event()

    async def slow(_: Claimed) -> None:
        async with db() as s:  # another worker took the job over
            await s.execute(update(Job).values(locked_by="someone-else"))
            await s.commit()
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    assert await run_one(q, {KIND: slow}, claimed) == "lost"
    assert cancelled.is_set()
    assert (await job(db, job_id)).locked_by == "someone-else"


# Idle mode (deploy on a database that scales to zero): an idle worker stops querying and wakes on
# activity or when the next job falls due.


class CountingQueue:
    """The real queue, counting how often the worker asks the database."""

    def __init__(self, inner: JobQueue) -> None:
        self.inner, self.claims, self.lookahead = inner, 0, 0

    async def claim(self, kinds, caps=None):  # type: ignore[no-untyped-def]
        self.claims += 1
        return await self.inner.claim(kinds, caps)

    async def next_due_s(self, kinds):  # type: ignore[no-untyped-def]
        self.lookahead += 1
        return await self.inner.next_due_s(kinds)

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)


async def test_next_due_reports_the_wait_until_a_job_is_claimable(db: Sessions) -> None:
    q = queue(db)
    assert await q.next_due_s([KIND]) is None  # nothing waits
    await add(db, "later", run_after=datetime.now(UTC) + timedelta(seconds=30))
    due = await q.next_due_s([KIND])
    assert due is not None and 25 < due <= 30
    await add(db, "now")
    assert await q.next_due_s([KIND]) == 0
    assert await q.next_due_s(["other_kind"]) is None  # only the kinds it handles


async def test_a_paused_job_is_not_due(db: Sessions) -> None:
    # A paused or over-budget run parks its jobs at run_after = PARKED (design §4).
    parked = await add(db, "parked")
    async with db() as s:
        await s.execute(update(Job).where(Job.id == parked).values(run_after=PARKED))
        await s.commit()
    assert await queue(db).next_due_s([KIND]) is None


async def test_an_idle_worker_stops_querying_until_woken(db: Sessions) -> None:
    activity = Activity(idle_after_s=0.1)
    counting = CountingQueue(queue(db))
    seen: list[str] = []

    async def handle(claimed: Claimed) -> None:
        seen.append(claimed.idempotency_key)

    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(counting, {KIND: handle}, slots=1, poll_s=0.02, stop=stop, activity=activity)  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.4)  # active for 0.1 s, then idle
    settled = counting.claims
    await asyncio.sleep(0.3)
    assert counting.claims == settled  # idle: no more claims
    assert counting.lookahead >= 1  # it asked once when the next job falls due
    await add(db, "x")
    activity.touch()  # a request arrived
    for _ in range(100):
        if seen:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)
    assert seen == ["x"]


async def test_an_idle_worker_wakes_when_a_retry_falls_due(db: Sessions) -> None:
    activity = Activity(idle_after_s=0.05)
    seen: list[str] = []

    async def handle(claimed: Claimed) -> None:
        seen.append(claimed.idempotency_key)

    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(queue(db), {KIND: handle}, slots=1, poll_s=0.02, stop=stop, activity=activity)
    )
    await asyncio.sleep(0.2)  # idle with nothing due
    await add(db, "retry", run_after=datetime.now(UTC) + timedelta(seconds=0.3))
    # Nobody touches the worker: an idle one sleeps until its last lookahead; the job above came
    # after it, so wake it once as a request would (the API enqueues inside a request).
    activity.touch()
    for _ in range(150):
        if seen:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)
    assert seen == ["retry"]


async def test_without_idle_mode_the_worker_keeps_polling(db: Sessions) -> None:
    counting = CountingQueue(queue(db))
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(counting, {KIND: lambda c: asyncio.sleep(0)}, slots=1, poll_s=0.02, stop=stop)  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.3)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)
    assert counting.claims > 5 and counting.lookahead == 0


@pytest.mark.parametrize(
    ("outcome", "touched"), [("waits", False), ("done", True), ("fails", True)]
)
async def test_only_a_job_that_ran_keeps_the_worker_awake(
    db: Sessions, outcome: str, touched: bool
) -> None:
    # A job that only waits (RetryLater, e.g. a connector offline) is no activity: an idle worker
    # must not keep a database that scales to zero awake for it (design §7.1).
    activity = Activity(idle_after_s=0.05)
    job_id = await add(db, "x")
    ran = asyncio.Event()

    async def handle(_: Claimed) -> None:
        ran.set()
        if outcome == "waits":
            raise RetryLater("connector offline", after_s=3600)
        if outcome == "fails":
            raise ConnectionError("down")

    await asyncio.sleep(0.1)  # idle before the job
    woken = activity.signal()
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(queue(db), {KIND: handle}, slots=1, poll_s=0.02, stop=stop, activity=activity)
    )
    await asyncio.wait_for(ran.wait(), 2)
    for _ in range(100):
        if (await job(db, job_id)).status != JobStatus.RUNNING:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)
    assert woken.is_set() is touched
