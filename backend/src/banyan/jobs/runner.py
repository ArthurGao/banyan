"""The worker loop: N slots claim and run jobs; a running handler keeps its lease alive."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Mapping

from banyan.jobs.queue import Claimed, JobQueue, RetryLater

log = logging.getLogger("banyan.jobs")

Handler = Callable[[Claimed], Awaitable[None]]
# Called after a job reached its next state (done, pending or dead): e.g. to settle what the job
# was part of.
Settled = Callable[[Claimed, str], Awaitable[None]]


class Activity:
    """Whether the worker may query the database. With `idle_after_s` set (a database that scales
    to zero, such as Neon), the worker polls only within that window after the last `touch` (a
    request, a finished job); idle, it asks once when the next job falls due and sleeps until then
    or until touched. Without it the worker polls forever, as before."""

    def __init__(self, idle_after_s: float | None = None) -> None:
        self.idle_after_s = idle_after_s
        self._last = time.monotonic()
        self._wake = asyncio.Event()

    @property
    def active(self) -> bool:
        return self.idle_after_s is None or time.monotonic() - self._last < self.idle_after_s

    def touch(self) -> None:
        self._last = time.monotonic()
        self._wake.set()
        self._wake = asyncio.Event()  # waiters hold the event they started with

    def signal(self) -> asyncio.Event:
        """Taken before a claim: a touch after that point wakes the following nap."""
        return self._wake

    async def nap(self, signal: asyncio.Event, wait_s: float | None, stop: asyncio.Event) -> None:
        waits = {asyncio.ensure_future(signal.wait()), asyncio.ensure_future(stop.wait())}
        try:
            await asyncio.wait(waits, timeout=wait_s, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()
            await asyncio.gather(*waits, return_exceptions=True)


async def sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    """Sleeps `seconds`, or less when `stop` is set meanwhile."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


async def run_worker(
    queue: JobQueue,
    handlers: Mapping[str, Handler],
    *,
    slots: int,
    caps: Mapping[str, int] | None = None,
    poll_s: float = 1.0,
    stop: asyncio.Event | None = None,
    on_settled: Settled | None = None,
    activity: Activity | None = None,
) -> None:
    stop = stop or asyncio.Event()
    activity = activity or Activity()
    await asyncio.gather(
        *(
            _slot(queue, handlers, caps or {}, poll_s, stop, on_settled, activity)
            for _ in range(slots)
        )
    )


async def run_one(queue: JobQueue, handlers: Mapping[str, Handler], job: Claimed) -> str:
    """Runs a claimed job to its next state: done, pending, dead, or lost (the lease went to
    another claim, so this handler is cancelled and leaves the job to its new holder)."""
    status, _ = await _run(queue, handlers, job)
    return status


async def _run(queue: JobQueue, handlers: Mapping[str, Handler], job: Claimed) -> tuple[str, bool]:
    """The job's next state, and whether it only waits (RetryLater: nothing ran to completion)."""
    work: asyncio.Future[None] = asyncio.ensure_future(handlers[job.kind](job))
    lease = asyncio.create_task(_keep_lease(queue, job))
    try:
        await asyncio.wait({work, lease}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        if not work.done():  # the lease was lost, or this worker is stopping
            work.cancel()
        lease.cancel()
        await asyncio.gather(work, lease, return_exceptions=True)
    if work.cancelled():
        return "lost", False
    exc = work.exception()
    if isinstance(exc, RetryLater):
        await queue.retry_later(job, exc)
        return "pending", True
    if exc is not None:
        status = await queue.fail(job, exc)
        log.warning("job %s (%s) failed, now %s: %s", job.id, job.kind, status, exc)
        return status, False
    await queue.complete(job)
    return "done", False


async def _slot(
    queue: JobQueue,
    handlers: Mapping[str, Handler],
    caps: Mapping[str, int],
    poll_s: float,
    stop: asyncio.Event,
    on_settled: Settled | None,
    activity: Activity,
) -> None:
    while not stop.is_set():
        signal = activity.signal()
        try:
            job = await queue.claim(handlers.keys(), caps)
        except Exception:
            log.exception("claiming a job failed")
            job = None
        if job is None:
            await activity.nap(signal, await _wait_for(queue, handlers, activity, poll_s), stop)
            continue
        status, waits = await _run(queue, handlers, job)
        if not waits:  # a job that only waits is no activity (an idle database stays asleep)
            activity.touch()
        if on_settled is not None:
            try:
                await on_settled(job, status)
            except Exception:
                log.exception("settling job %s failed", job.id)


async def _wait_for(
    queue: JobQueue, handlers: Mapping[str, Handler], activity: Activity, poll_s: float
) -> float | None:
    """How long an empty claim sleeps: `poll_s` while active; idle, until the next job falls due
    (None: until touched)."""
    if activity.active:
        return poll_s
    try:
        due = await queue.next_due_s(handlers.keys())
    except Exception:
        log.exception("looking ahead for jobs failed")
        return poll_s
    return None if due is None else max(due, poll_s)


async def _keep_lease(queue: JobQueue, job: Claimed) -> None:
    interval = max(queue.lease.total_seconds() / 3, 0.05)
    while True:
        await asyncio.sleep(interval)
        if not await queue.heartbeat(job):
            log.warning("job %s lost its lease to another worker", job.id)
            return
