"""Explain and ask over SSE (design §5.2, §9) on the real test database: the commit point writes
the answer, its usage and its jobs together; failures and aborts enqueue nothing."""

import asyncio
import contextlib
import dataclasses
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from banyan.ids import uuid7
from banyan.llm import CallContext, Role, UsageCollector, UsageRecord
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.models import Job, JobKind, Message, MessageRole, MessageStatus, UsageLog
from banyan.pipeline import record
from banyan.services import answers
from banyan.steward import FakeSteward
from banyan.worker.sweep import sweep_stale_streams
from tests.conftest import (
    API_TOKEN,
    NOT_FRESH,
    Sessions,
    app_client,
    create_branch,
    create_node,
    create_topic,
    facade_refusal,
    rows,
    settings_for,
    sse_events,
)

EXPLANATION = "A Service gives a set of pods one stable virtual IP and DNS name."


async def _node(api: httpx.AsyncClient) -> dict[str, Any]:
    topic = await create_topic(api)
    return await create_node(api, topic["id"], "Services", summary="Stable IPs")


async def _db(db: Sessions) -> dict[str, list[Any]]:
    return {
        "messages": await rows(db, Message),
        "usage": await rows(db, UsageLog),
        "jobs": [j for j in await rows(db, Job) if j.kind != "collection_ensure"],
    }


async def test_explaining_a_node_streams_then_commits_everything_together(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, EXPLANATION)
    node = await _node(api)

    events = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    names = [n for n, _ in events]
    assert names[0] == "path" and names[-1] == "done" and "token" in names
    message_id = events[0][1]["detail"]["message_id"]
    assert "".join(d["text"] for n, d in events if n == "token") == EXPLANATION
    done = events[-1][1]
    assert (done["message_id"], done["source"], done["warnings"]) == (message_id, "llm", [])
    assert [p["step"] for p in done["path"]] == [
        "scope", "freshness", "retrieve", "judge", "answer", "writeback",
    ]  # fmt: skip

    saved = await _db(db)
    (message,) = saved["messages"]
    assert (str(message.id), message.status, message.content_md) == (
        message_id, MessageStatus.DONE, EXPLANATION,
    )  # fmt: skip
    assert message.provenance == (
        "judge.freshness:fake:fake-judge.freshness,node.explain:fake:fake-node.explain"
    )
    # node and topic scopes; with one topic the "all" scope is the topic and is not repeated
    assert len(message.steward_retrieval_ids) == 2
    assert [(u.role, u.ok, str(u.message_id)) for u in saved["usage"]] == [
        ("judge.freshness", True, message_id), ("node.explain", True, message_id),
    ]  # fmt: skip
    assert sorted(j.idempotency_key for j in saved["jobs"]) == [
        f"kb_propose:{message_id}", f"notes_update:{message_id}",
    ]  # fmt: skip

    detail = (await api.get(f"/v1/nodes/{node['id']}")).json()
    assert detail["explanation"]["content_md"] == EXPLANATION
    assert detail["node"]["status"] == "learning"
    assert [b["kind"] for b in detail["branches"]] == ["main"]
    assert (await api.post(f"/v1/nodes/{node['id']}/explain")).status_code == 409


async def test_asking_in_a_branch_sends_the_history_and_the_explanation(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH, NOT_FRESH, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, EXPLANATION)
    fake_llm.script(Role.ANSWER_COMPOSE, "ClusterIP is the default type.", "Use NodePort.")
    node = await _node(api)
    await api.post(f"/v1/nodes/{node['id']}/explain")
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    url = f"/v1/branches/{branch['id']}/ask"

    first = sse_events((await api.post(url, json={"question": "Default type?"})).text)
    assert first[-1][0] == "done"
    await api.post(url, json={"question": "And from outside the cluster?"})

    second = fake_llm.calls_of(Role.ANSWER_COMPOSE)[1].prompt
    assert "Default type?" in second and "ClusterIP is the default type." in second
    assert EXPLANATION in second and "And from outside the cluster?" in second
    messages = (await api.get(f"/v1/branches/{branch['id']}")).json()["messages"]
    assert [(m["role"], m["content_md"]) for m in messages] == [
        ("user", "Default type?"), ("assistant", "ClusterIP is the default type."),
        ("user", "And from outside the cluster?"), ("assistant", "Use NodePort."),
    ]  # fmt: skip
    latest = (await api.get(f"/v1/branches/{branch['id']}/messages/latest")).json()
    assert (latest["content_md"], latest["status"]) == ("Use NodePort.", "done")


async def test_a_failed_answer_is_retried_without_asking_the_question_again(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    """Design §9: the question that got no answer is answered again; the learner's message is
    not written twice, and the history is what it was."""
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH, NOT_FRESH, NOT_FRESH)
    fake_llm.script(
        Role.ANSWER_COMPOSE, "ClusterIP is the default.", ConnectionError("down"), "Use NodePort."
    )
    node = await _node(api)
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    url = f"/v1/branches/{branch['id']}/ask"
    await api.post(url, json={"question": "Default type?"})
    failed = sse_events((await api.post(url, json={"question": "And from outside?"})).text)
    assert failed[-1][0] == "error"
    failed_id = (await api.get(f"/v1/branches/{branch['id']}/messages/latest")).json()["id"]

    retried = sse_events((await api.post(f"/v1/messages/{failed_id}/retry")).text)
    assert [retried[0][0], retried[-1][0]] == ["path", "done"]
    assert retried[-1][1]["message_id"] != failed_id
    messages = (await api.get(f"/v1/branches/{branch['id']}")).json()["messages"]
    assert [(m["role"], m["content_md"]) for m in messages] == [
        ("user", "Default type?"), ("assistant", "ClusterIP is the default."),
        ("user", "And from outside?"), ("assistant", "Use NodePort."),
    ]  # fmt: skip
    prompt = fake_llm.calls_of(Role.ANSWER_COMPOSE)[-1].prompt
    assert prompt.count("And from outside?") == 1 and "ClusterIP is the default." in prompt
    assert [m.status for m in (await _db(db))["messages"] if m.role == MessageRole.ASSISTANT] == [
        MessageStatus.DONE, MessageStatus.FAILED, MessageStatus.DONE,
    ]  # fmt: skip

    # Answered now: nothing is left to retry, with the old id or the new one.
    for message_id in (failed_id, retried[-1][1]["message_id"]):
        assert (await api.post(f"/v1/messages/{message_id}/retry")).status_code == 409
    assert (await api.post(f"/v1/messages/{uuid.uuid4()}/retry")).status_code == 404
    assert len(fake_llm.calls_of(Role.ANSWER_COMPOSE)) == 3


async def test_an_older_failed_answer_cannot_be_retried_into_a_newer_question(
    api: httpx.AsyncClient, fake_llm: FakeLLM
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH, NOT_FRESH, NOT_FRESH)
    fake_llm.script(Role.ANSWER_COMPOSE, ConnectionError("down"), ConnectionError("down"), "Yes.")
    node = await _node(api)
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    latest = f"/v1/branches/{branch['id']}/messages/latest"
    await api.post(f"/v1/branches/{branch['id']}/ask", json={"question": "First?"})
    first_failed = (await api.get(latest)).json()["id"]
    await api.post(f"/v1/branches/{branch['id']}/ask", json={"question": "Second?"})
    second_failed = (await api.get(latest)).json()["id"]

    assert (await api.post(f"/v1/messages/{first_failed}/retry")).status_code == 409
    assert len(fake_llm.calls_of(Role.ANSWER_COMPOSE)) == 2  # nothing was asked of the model
    retried = sse_events((await api.post(f"/v1/messages/{second_failed}/retry")).text)
    assert retried[-1][0] == "done"
    assert "Second?" in fake_llm.calls_of(Role.ANSWER_COMPOSE)[-1].prompt


async def test_a_failed_explanation_is_retried(api: httpx.AsyncClient, fake_llm: FakeLLM) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, ConnectionError("down"), EXPLANATION)
    node = await _node(api)
    failed = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    failed_id = failed[0][1]["detail"]["message_id"]

    retried = sse_events((await api.post(f"/v1/messages/{failed_id}/retry")).text)
    assert retried[-1][0] == "done"
    detail = (await api.get(f"/v1/nodes/{node['id']}")).json()
    assert detail["explanation"]["content_md"] == EXPLANATION


async def test_an_offline_connector_streams_its_own_code_and_a_fixed_message(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, facade_refusal())
    node = await _node(api)
    events = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    assert events[-1] == ("error", {
        "code": "connector_offline",
        "message": "node.explain failed (provider): the subscription connector is offline",
    })  # fmt: skip
    (message,) = (await _db(db))["messages"]
    assert message.status == MessageStatus.FAILED  # retryable, like any failed answer


async def test_a_failed_role_marks_the_answer_failed_with_usage_and_no_jobs(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, ConnectionError("provider down"))
    node = await _node(api)
    events = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    assert events[-1] == ("error", {"code": "role_provider", "message": events[-1][1]["message"]})

    saved = await _db(db)
    (message,) = saved["messages"]
    assert message.status == MessageStatus.FAILED
    assert [p["step"] for p in message.path][-1] == "answer"
    assert [(u.role, u.ok, u.error_kind) for u in saved["usage"]] == [
        ("judge.freshness", True, None), ("node.explain", False, "provider"),
    ]  # fmt: skip
    assert saved["jobs"] == []
    # A failed explanation can be retried: the node has no explanation yet.
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, EXPLANATION)
    retry = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    assert retry[-1][0] == "done"


async def test_a_second_stream_on_a_branch_is_a_409(api: httpx.AsyncClient, db: Sessions) -> None:
    node = await _node(api)
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    async with db() as s:
        s.add(Message(branch_id=uuid.UUID(branch["id"]), role=MessageRole.ASSISTANT,
                      status=MessageStatus.STREAMING))  # fmt: skip
        await s.commit()
    response = await api.post(f"/v1/branches/{branch['id']}/ask", json={"question": "Q?"})
    assert response.status_code == 409
    # The refused question was not stored either (one transaction with the placeholder).
    assert (await api.get(f"/v1/branches/{branch['id']}")).json()["messages"] == []


async def test_a_closed_branch_takes_no_questions(api: httpx.AsyncClient) -> None:
    node = await _node(api)
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    await api.patch(f"/v1/branches/{branch['id']}", json={"closed": True})
    response = await api.post(f"/v1/branches/{branch['id']}/ask", json={"question": "Q?"})
    assert response.status_code == 409


RuntimeFor = Callable[[FakeLLM], answers.Runtime]


@pytest.fixture
def runtime_for(db: Sessions) -> RuntimeFor:
    """A Runtime on the test schema, to drive `stream_answer` directly as the SSE response does."""

    def build(fake: FakeLLM) -> answers.Runtime:
        return answers.Runtime(
            llm=fake.client(), steward=FakeSteward(), sessions=db, user_id="owner",
            history_budget=2000, running=answers.RunningAnswers(),
        )  # fmt: skip

    return build


SLOW = {Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: ["x" * 400]}


def _running(rt: answers.Runtime) -> answers.RunningAnswers:
    assert rt.running is not None
    return rt.running


async def _leave_mid_answer(rt: answers.Runtime, node_id: str) -> uuid.UUID:
    """Starts an explanation and goes away at its first token, as a client that disconnects does
    (the SSE response closes the stream). Returns the placeholder's id."""
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node_id))
    stream = answers.stream_answer(inp, rt)
    async for event in stream:
        if type(event).__name__ == "TokenEvent":
            break
    await stream.aclose()
    return inp.message_id


async def _ended(db: Sessions, message_id: uuid.UUID) -> Message:
    async def poll() -> Message:
        while True:
            async with db() as s:
                message = await s.get(Message, message_id)
            assert message is not None
            if message.status != MessageStatus.STREAMING:
                return message
            await asyncio.sleep(0.02)

    return await asyncio.wait_for(poll(), timeout=10)


async def test_a_client_leaving_mid_answer_lets_it_finish_and_commit(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor
) -> None:
    """Owner decision 2026-12-01 (design §9): leaving the page is not a stop."""
    node = await _node(api)
    rt = runtime_for(FakeLLM(SLOW, delay_s=0.02))
    message_id = await _leave_mid_answer(rt, node["id"])
    async with db() as s:
        placeholder = await s.get(Message, message_id)
    assert placeholder is not None and placeholder.status == MessageStatus.STREAMING

    message = await _ended(db, message_id)
    assert (message.status, message.content_md) == (MessageStatus.DONE, "x" * 400)
    saved = await _db(db)
    assert [(u.role, u.ok, u.error_kind) for u in saved["usage"]] == [
        ("judge.freshness", True, None), ("node.explain", True, None),
    ]  # fmt: skip
    assert len(saved["jobs"]) == 2
    latest = (await api.get(f"/v1/branches/{message.branch_id}/messages/latest")).json()
    assert latest["status"] == "done"


async def test_a_client_gone_before_the_first_event_still_gets_its_answer(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor
) -> None:
    """The placeholder is committed before the stream opens: a stream nobody ever reads must not
    leave it `streaming` with nothing writing it."""
    node = await _node(api)
    rt = runtime_for(FakeLLM(SLOW, delay_s=0.01))
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))
    stream = answers.stream_answer(inp, rt)
    await stream.aclose()  # closed without one event read
    message = await _ended(db, inp.message_id)
    assert (message.status, message.content_md) == (MessageStatus.DONE, "x" * 400)


async def test_a_job_whose_stream_is_closed_is_still_cancelled(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor
) -> None:
    node = await _node(api)
    rt = dataclasses.replace(runtime_for(FakeLLM(SLOW, delay_s=0.02)), running=None)
    message_id = await _leave_mid_answer(rt, node["id"])
    async with db() as s:
        message = await s.get(Message, message_id)
    assert message is not None and message.status == MessageStatus.ABORTED


async def test_stopping_while_watching_ends_the_stream_without_done(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor
) -> None:
    node = await _node(api)
    rt = runtime_for(FakeLLM(SLOW, delay_s=0.02))
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))
    seen: list[str] = []
    stopped = False
    async for event in answers.stream_answer(inp, rt):
        seen.append(type(event).__name__)
        if seen[-1] == "TokenEvent" and not stopped:
            stopped = True
            assert await _running(rt).stop(inp.message_id) is True
    assert "TokenEvent" in seen and "DoneEvent" not in seen
    saved = await _db(db)
    assert [m.status for m in saved["messages"]] == [MessageStatus.ABORTED]
    assert [(u.role, u.ok, u.error_kind) for u in saved["usage"]] == [
        ("judge.freshness", True, None), ("node.explain", False, "aborted"),
    ]  # fmt: skip
    assert saved["jobs"] == []
    assert await _running(rt).stop(inp.message_id) is False  # nothing left to stop


async def test_stopping_while_a_failure_is_being_recorded_does_not_leave_it_streaming(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """Like the commit point: once an outcome is being written, a stop lets it finish. Cancelled
    halfway, the placeholder would stay `streaming` until the sweeper."""
    node = await _node(api)
    rt = runtime_for(
        FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: [ConnectionError("down")]})
    )
    recording = asyncio.Event()
    real_ended = record.ended

    async def slow_ended(*args: Any) -> None:
        recording.set()
        await asyncio.sleep(0.2)
        await real_ended(*args)

    monkeypatch.setattr(record, "ended", slow_ended)
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))
    stream = answers.stream_answer(inp, rt)
    await asyncio.wait_for(recording.wait(), timeout=5)
    assert await _running(rt).stop(inp.message_id) is True
    await stream.aclose()

    saved = await _db(db)
    assert [m.status for m in saved["messages"]] == [MessageStatus.FAILED]
    assert [(u.role, u.ok, u.error_kind) for u in saved["usage"]] == [
        ("judge.freshness", True, None), ("node.explain", False, "provider"),
    ]  # fmt: skip


@contextlib.asynccontextmanager
async def _slow_app(url: str) -> AsyncIterator[tuple[httpx.AsyncClient, answers.Runtime]]:
    """The app with a slow model, and a Runtime as its requests get it (same running answers)."""
    app = create_app(
        settings_for(url), steward=FakeSteward(), llm=FakeLLM(SLOW, delay_s=0.02).client()
    )
    async with app_client(app, token=API_TOKEN) as client:
        state = app.state
        yield (
            client,
            answers.Runtime.from_settings(
                state.llm, state.steward, state.sessions, state.settings, running=state.running
            ),
        )


async def test_the_stop_route_aborts_an_answer_nobody_is_watching(
    migrated_url: str, db: Sessions
) -> None:
    async with _slow_app(migrated_url) as (client, rt):
        node = await _node(client)
        message_id = await _leave_mid_answer(rt, node["id"])

        assert (await client.post(f"/v1/messages/{message_id}/stop")).status_code == 204
        saved = await _db(db)
        assert [m.status for m in saved["messages"]] == [MessageStatus.ABORTED]
        assert [(u.role, u.ok, u.error_kind) for u in saved["usage"]] == [
            ("judge.freshness", True, None), ("node.explain", False, "aborted"),
        ]  # fmt: skip
        assert saved["jobs"] == []
        # Stopping what already ended changes nothing; an unknown answer is a 404.
        assert (await client.post(f"/v1/messages/{message_id}/stop")).status_code == 204
        assert [m.status for m in (await _db(db))["messages"]] == [MessageStatus.ABORTED]
        assert (await client.post(f"/v1/messages/{uuid.uuid4()}/stop")).status_code == 404


async def test_shutting_down_aborts_the_answers_still_running(
    migrated_url: str, db: Sessions
) -> None:
    async with _slow_app(migrated_url) as (client, rt):
        node = await _node(client)
        message_id = await _leave_mid_answer(rt, node["id"])
    async with db() as s:
        message = await s.get(Message, message_id)
    assert message is not None and message.status == MessageStatus.ABORTED


async def test_leaving_after_the_commit_point_keeps_the_answer(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor
) -> None:
    node = await _node(api)
    fake = FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: [EXPLANATION]})
    rt = runtime_for(fake)
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))
    stream = answers.stream_answer(inp, rt)
    async for event in stream:
        if type(event).__name__ == "DoneEvent":
            break
    await stream.aclose()

    saved = await _db(db)
    assert [m.status for m in saved["messages"]] == [MessageStatus.DONE]
    assert len(saved["usage"]) == 2 and len(saved["jobs"]) == 2


async def test_stopping_while_the_answer_is_being_committed_keeps_it(
    api: httpx.AsyncClient, db: Sessions, runtime_for: RuntimeFor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """The commit point (design §9): once the commit has started, a stop lets it finish and the
    answer is not marked aborted or its usage written twice."""
    node = await _node(api)
    rt = runtime_for(FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: [EXPLANATION]}))
    committing = asyncio.Event()
    real_done = record.done

    async def slow_done(*args: Any) -> None:
        committing.set()
        await asyncio.sleep(0.2)
        await real_done(*args)

    monkeypatch.setattr(record, "done", slow_done)
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))
    stream = answers.stream_answer(inp, rt)

    async def consume() -> None:
        async for _ in stream:
            pass

    consumer = asyncio.create_task(consume())
    await asyncio.wait_for(committing.wait(), timeout=5)
    assert await _running(rt).stop(inp.message_id) is True  # the learner stops mid-commit
    await asyncio.wait_for(consumer, timeout=5)

    saved = await _db(db)
    assert [m.status for m in saved["messages"]] == [MessageStatus.DONE]
    assert [(u.role, u.ok) for u in saved["usage"]] == [
        ("judge.freshness", True),
        ("node.explain", True),
    ]
    assert len(saved["jobs"]) == 2


async def test_ending_an_already_committed_answer_changes_nothing(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions, runtime_for: RuntimeFor
) -> None:
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, EXPLANATION)
    node = await _node(api)
    await api.post(f"/v1/nodes/{node['id']}/explain")
    (message,) = (await _db(db))["messages"]

    late = UsageCollector()
    late.add(
        UsageRecord(
            role="node.explain",
            provider="fake",
            model="m",
            attempt=1,
            input_tokens=1,
            output_tokens=1,
            ok=False,
            error_kind="aborted",
            latency_ms=1,
            context=CallContext(message_id=message.id),
        )
    )
    rt = runtime_for(FakeLLM())
    await record.ended(rt.sessions, message.id, MessageStatus.ABORTED, late, [])

    saved = await _db(db)
    assert [m.status for m in saved["messages"]] == [MessageStatus.DONE]
    assert len(saved["usage"]) == 2


async def test_latest_is_deterministic_when_timestamps_tie(
    api: httpx.AsyncClient, db: Sessions
) -> None:
    node = await _node(api)
    branch = (await api.post(f"/v1/nodes/{node['id']}/branches", json={"title": "Q"})).json()
    at = datetime.now(UTC)
    older, newer = sorted([uuid7(), uuid7()])  # UUIDv7: a later id sorts higher
    async with db() as s:
        for message_id, text in [(newer, "newer"), (older, "older")]:
            s.add(Message(id=message_id, branch_id=uuid.UUID(branch["id"]),
                          role=MessageRole.ASSISTANT, status=MessageStatus.DONE, content_md=text,
                          created_at=at))  # fmt: skip
        await s.commit()
    for _ in range(5):
        latest = (await api.get(f"/v1/branches/{branch['id']}/messages/latest")).json()
        assert latest["content_md"] == "newer"


async def test_an_answer_commits_even_when_a_notes_update_is_already_waiting(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    """The explanation's notes_update shares dedupe key notes:<node> with one already waiting (e.g.
    from a closed branch): the second is merged away, not an error that loses the answer."""
    node = await _node(api)
    async with db() as s:
        s.add(Job(kind=JobKind.NOTES_UPDATE, idempotency_key="notes_update:earlier",
                  payload={"node_id": node["id"]}, dedupe_key=f"notes:{node['id']}"))  # fmt: skip
        await s.commit()
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, EXPLANATION)
    events = sse_events((await api.post(f"/v1/nodes/{node['id']}/explain")).text)
    assert events[-1][0] == "done", events[-1]
    db_rows = await _db(db)
    assert [m.status for m in db_rows["messages"]] == [MessageStatus.DONE]
    assert sorted(j.kind for j in db_rows["jobs"]) == [JobKind.KB_PROPOSE, JobKind.NOTES_UPDATE]


async def test_a_long_answer_is_not_swept_as_stale_while_it_runs(
    api: httpx.AsyncClient, db: Sessions
) -> None:
    """The sweeper fails abandoned placeholders only: a running answer keeps its own fresh."""
    node = await _node(api)
    fake = FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.NODE_EXPLAIN: ["x" * 180]},
                   delay_s=0.1)  # about 1.5 s of streaming  # fmt: skip
    rt = answers.Runtime(llm=fake.client(), steward=FakeSteward(), sessions=db, user_id="owner",
                         history_budget=2000, stale_s=0.6)  # fmt: skip
    async with rt.sessions() as s:
        inp = await answers.start_explain(s, uuid.UUID(node["id"]))

    async def sweep_often() -> None:
        while True:
            await sweep_stale_streams(db, older_than_s=0.6)
            await asyncio.sleep(0.05)

    sweeper = asyncio.create_task(sweep_often())
    try:
        events = [e async for e in answers.stream_answer(inp, rt)]
    finally:
        sweeper.cancel()
    assert type(events[-1]).__name__ == "DoneEvent"
    assert [m.status for m in (await _db(db))["messages"]] == [MessageStatus.DONE]


async def test_edited_topic_instructions_reach_the_next_answer(
    api: httpx.AsyncClient, fake_llm: FakeLLM
) -> None:
    topic = await create_topic(api)
    node = await create_node(api, topic["id"], "Generics")
    branch_id = await create_branch(api, node["id"])
    await api.patch(f"/v1/topics/{topic['id']}", json={"instructions": "Use Java analogies."})
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.ANSWER_COMPOSE, "An answer.")
    await api.post(f"/v1/branches/{branch_id}/ask", json={"question": "What is erasure?"})
    assert "Use Java analogies." in fake_llm.calls_of(Role.ANSWER_COMPOSE)[0].prompt
