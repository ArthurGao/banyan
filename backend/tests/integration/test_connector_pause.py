"""Background jobs while the lite-aicli connector is offline (design §7.1, provider `aicli`; owner
decision 2026-11-30: they pause indefinitely). A pause spends no attempt and has no 24 h window;
the connector coming back makes the paused jobs due at once."""

import asyncio
import dataclasses
import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from banyan.jobs.queue import PARKED
from banyan.jobs.runner import Activity
from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.models import Branch, Job, JobKind, JobStatus, Message, MessageStatus, UsageLog
from banyan.worker.connector import (
    BUSY_REASON,
    BUSY_RETRY_S,
    OFFLINE_REASON,
    OFFLINE_RETRY_S,
    OVER_LIMIT_REASON,
    Connector,
    retry_after_s,
    watch,
)
from banyan.worker.context import WorkerContext
from banyan.worker.run import queue_for
from tests.conftest import (
    NOT_FRESH,
    Sessions,
    create_node,
    create_topic,
    explained_node,
    facade_refusal,
    rows,
    run_next,
    worker_ctx,
)

NOTES = json.dumps({"summary": "s", "key_points": ["back online"], "examples": [], "pitfalls": [],
                    "branch_highlights": []})  # fmt: skip


async def the_job(db: Sessions, kind: JobKind) -> Job:
    (job,) = [j for j in await rows(db, Job) if j.kind == kind]
    return job


def seconds_until(when: datetime) -> float:
    return (when - datetime.now(UTC)).total_seconds()


async def make_due(db: Sessions, job_id: uuid.UUID, **values: Any) -> None:
    async with db() as s:
        await s.execute(
            update(Job).where(Job.id == job_id).values(run_after=datetime.now(UTC), **values)
        )
        await s.commit()


async def until(check: Callable[[], Any], timeout_s: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not await check():
        if loop.time() > deadline:
            raise TimeoutError("the condition did not hold in time")
        await asyncio.sleep(0.02)


async def test_an_offline_notes_update_pauses_for_days_without_spending_attempts(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions, migrated_url: str
) -> None:
    _, node_id, _ = await explained_node(api, fake_llm, "Services give pods a stable IP.")
    writer = FakeLLM({Role.NOTES_UPDATE: [facade_refusal() for _ in range(8)]})
    c = worker_ctx(db, migrated_url, writer, job_max_attempts=6)

    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "pending"
    job = await the_job(db, JobKind.NOTES_UPDATE)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.PENDING, 0, OFFLINE_REASON)
    assert OFFLINE_RETRY_S - 10 < seconds_until(job.run_after) <= OFFLINE_RETRY_S

    # Three days later and more tries than max_attempts: still waiting, nothing spent.
    for _ in range(7):
        await make_due(db, job.id, created_at=datetime.now(UTC) - timedelta(days=3))
        assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "pending"
    job = await the_job(db, JobKind.NOTES_UPDATE)
    assert (job.status, job.attempts) == (JobStatus.PENDING, 0)
    assert len(writer.calls_of(Role.NOTES_UPDATE)) == 8
    assert (await api.get(f"/v1/nodes/{node_id}/notes")).json()["version"] == 0


async def test_the_connector_coming_back_makes_the_paused_jobs_due_and_they_finish(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions, migrated_url: str
) -> None:
    _, node_id, _ = await explained_node(api, fake_llm, "Services give pods a stable IP.")
    writer = FakeLLM({Role.NOTES_UPDATE: [facade_refusal(), NOTES]})
    c = worker_ctx(db, migrated_url, writer)
    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "pending"
    async with db() as s:  # another job waiting for another reason stays where it is
        other = Job(kind=JobKind.COLLECTION_ENSURE, idempotency_key="other", payload={},
                    last_error="the run is not running", run_after=PARKED)  # fmt: skip
        s.add(other)
        await s.commit()
    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) is None  # paused, not due

    online = False
    connector = Connector(online=lambda: online, serves=lambda role: True)
    activity = Activity(idle_after_s=0.01)
    woken = activity.signal()  # set by the next touch
    stop = asyncio.Event()
    watcher = asyncio.create_task(watch(connector, queue_for(c), activity, stop, every_s=0.01))
    try:
        await asyncio.sleep(0.1)  # offline: nothing changes, and the idle worker is not woken
        assert seconds_until((await the_job(db, JobKind.NOTES_UPDATE)).run_after) > 60
        assert not woken.is_set()

        online = True

        async def due() -> bool:
            return seconds_until((await the_job(db, JobKind.NOTES_UPDATE)).run_after) <= 0

        await until(due)
        assert woken.is_set()  # the idle worker is woken to take it
        assert connector.paused == 0  # counted once after a start, then known
    finally:
        stop.set()
        await asyncio.wait_for(watcher, 5)

    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "done"
    got = (await api.get(f"/v1/nodes/{node_id}/notes")).json()
    assert (got["version"], got["content"]["key_points"]) == (1, ["back online"])
    (still,) = [j for j in await rows(db, Job) if j.idempotency_key == "other"]
    assert (still.status, still.run_after.year) == (JobStatus.PENDING, 9999)  # untouched


async def explain_job(api: httpx.AsyncClient, db: Sessions) -> str:
    topic = await create_topic(api)
    node = await create_node(api, topic["id"], "Services")
    async with db() as s:
        s.add(Job(kind=JobKind.NODE_EXPLAIN, idempotency_key="explain",
                  payload={"node_id": node["id"]}))  # fmt: skip
        await s.commit()
    node_id: str = node["id"]
    return node_id


async def messages_of(db: Sessions, node_id: str) -> list[MessageStatus]:
    async with db() as s:
        found = await s.scalars(
            select(Message.status).join(Branch, Message.branch_id == Branch.id)
            .where(Branch.node_id == uuid.UUID(node_id))
        )  # fmt: skip
        return list(found)


def with_connector(ctx: WorkerContext, connector: Connector) -> WorkerContext:
    return dataclasses.replace(ctx, connector=connector)


async def test_a_background_explanation_waits_for_the_connector_without_a_trace(
    api: httpx.AsyncClient, db: Sessions, migrated_url: str
) -> None:
    node_id = await explain_job(api, db)
    online = False
    connector = Connector(online=lambda: online, serves=lambda role: role == Role.NODE_EXPLAIN,
                          paused=0)  # fmt: skip
    model = FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: ["Pods behind one IP."]})
    c = with_connector(worker_ctx(db, migrated_url, model), connector)
    job_id = (await the_job(db, JobKind.NODE_EXPLAIN)).id

    for _ in range(2):  # offline: paused before anything is written or called
        await make_due(db, job_id)
        assert await run_next(c, [JobKind.NODE_EXPLAIN.value]) == "pending"
    job = await the_job(db, JobKind.NODE_EXPLAIN)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.PENDING, 0, OFFLINE_REASON)
    assert OFFLINE_RETRY_S - 10 < seconds_until(job.run_after) <= OFFLINE_RETRY_S
    assert await messages_of(db, node_id) == []
    assert model.calls == [] and connector.paused == 2

    online = True
    await make_due(db, job_id)
    assert await run_next(c, [JobKind.NODE_EXPLAIN.value]) == "done"
    assert await messages_of(db, node_id) == [MessageStatus.DONE]


async def test_a_background_explanation_refused_as_offline_leaves_only_its_usage(
    api: httpx.AsyncClient, db: Sessions, migrated_url: str
) -> None:
    # The hub said online (or there is none in this process), the call still met no connector.
    node_id = await explain_job(api, db)
    model = FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: [facade_refusal()]})
    assert await run_next(worker_ctx(db, migrated_url, model), [JobKind.NODE_EXPLAIN.value]) == (
        "pending"
    )
    job = await the_job(db, JobKind.NODE_EXPLAIN)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.PENDING, 0, OFFLINE_REASON)
    assert await messages_of(db, node_id) == []  # the placeholder is gone, not `failed`
    usage = [(u.role, u.ok, u.error_kind, u.message_id) for u in await rows(db, UsageLog)]
    assert usage == [
        ("judge.freshness", True, None, None),
        ("node.explain", False, "provider", None),
    ]


@dataclasses.dataclass
class FakeQueue:
    results: list[int | Exception]
    calls: int = 0

    async def due_now(self, reason: str) -> int:
        assert reason == OFFLINE_REASON
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


async def flip(state: dict[str, bool], value: bool, settle_s: float = 0.08) -> None:
    state["online"] = value
    await asyncio.sleep(settle_s)


async def test_a_reconnect_queries_and_wakes_only_when_something_waits() -> None:
    state = {"online": False}
    connector = Connector(online=lambda: state["online"], serves=lambda role: True)
    queue = FakeQueue([0, 1])
    activity = Activity(idle_after_s=0.01)
    stop = asyncio.Event()
    watcher = asyncio.create_task(watch(connector, queue, activity, stop, every_s=0.01))  # type: ignore[arg-type]
    try:
        woken = activity.signal()
        await flip(state, True)  # unknown after a start: one query, nothing to resume
        assert (queue.calls, woken.is_set(), connector.paused) == (1, False, 0)
        await flip(state, False)
        await flip(state, True)  # known to be zero: no query
        assert queue.calls == 1
        connector.paused_offline()  # a job paused meanwhile
        await flip(state, False)
        await flip(state, True)
        assert (queue.calls, woken.is_set(), connector.paused) == (2, True, 0)
    finally:
        stop.set()
        await asyncio.wait_for(watcher, 5)


async def test_a_failing_watcher_backs_off_logs_one_line_and_keeps_going(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state = {"online": True, "broken": True}

    def online() -> bool:
        if state.pop("broken", False):
            raise RuntimeError("registry hiccup")
        return state["online"]

    connector = Connector(online=online, serves=lambda role: True)
    queue = FakeQueue([OSError("db down"), OSError("db down"), 3])
    activity = Activity(idle_after_s=0.01)
    woken = activity.signal()
    stop = asyncio.Event()
    with caplog.at_level(logging.WARNING, logger="banyan.worker"):
        watcher = asyncio.create_task(
            watch(connector, queue, activity, stop, every_s=0.01, retry_s=0.01)  # type: ignore[arg-type]
        )
        try:
            for _ in range(200):
                if woken.is_set():
                    break
                await asyncio.sleep(0.01)
        finally:
            stop.set()
            await asyncio.wait_for(watcher, 5)
    assert (queue.calls, woken.is_set()) == (3, True)
    warnings = [r for r in caplog.records if r.name == "banyan.worker"]
    assert len(warnings) == 3  # the registry error and two database errors, one line each
    assert all(r.exc_info is None for r in warnings)
    assert "OSError" in warnings[-1].getMessage()


async def test_a_daily_limit_pauses_until_it_resets_and_a_reconnect_does_not_wake_it(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions, migrated_url: str
) -> None:
    await explained_node(api, fake_llm, "Services give pods a stable IP.")
    writer = FakeLLM({Role.NOTES_UPDATE: [facade_refusal("liteaicli_over_limit", 429)]})
    c = worker_ctx(db, migrated_url, writer)
    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "pending"
    job = await the_job(db, JobKind.NOTES_UPDATE)
    assert (job.attempts, job.last_error) == (0, OVER_LIMIT_REASON)
    assert 0 < seconds_until(job.run_after) <= 6 * 3600
    assert await queue_for(c).due_now(OFFLINE_REASON) == 0  # what a reconnect does
    assert (await the_job(db, JobKind.NOTES_UPDATE)).run_after == job.run_after


def test_a_daily_limit_waits_for_local_midnight_at_most_six_hours() -> None:
    tz = datetime.now().astimezone().tzinfo
    late = datetime(2026, 11, 30, 23, 0, tzinfo=tz)
    early = datetime(2026, 11, 30, 1, 30, tzinfo=tz)
    assert retry_after_s("over_limit", late) == 3600
    assert retry_after_s("over_limit", early) == 6 * 3600
    assert retry_after_s("connector_offline", late) == OFFLINE_RETRY_S


async def test_a_busy_subscription_pauses_a_job_briefly(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions, migrated_url: str
) -> None:
    # lite-aicli's slots are all taken (429 liteaicli_busy): wait a little, spend no attempt.
    await explained_node(api, fake_llm, "Services give pods a stable IP.")
    writer = FakeLLM({Role.NOTES_UPDATE: [facade_refusal("liteaicli_busy", 429)]})
    c = worker_ctx(db, migrated_url, writer)
    assert await run_next(c, [JobKind.NOTES_UPDATE.value]) == "pending"
    job = await the_job(db, JobKind.NOTES_UPDATE)
    assert (job.attempts, job.last_error) == (0, BUSY_REASON)
    assert 0 < seconds_until(job.run_after) <= BUSY_RETRY_S == 30
